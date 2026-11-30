const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const ROOT = path.resolve(__dirname, '..');
// 兼容两种布局：技能包（<pkg>/scripts/*.js）与仓库（query/*.js）
const CODE_ROOT = fs.existsSync(path.join(ROOT, 'scripts', 'qcc_batch3_v2.js'))
  ? path.join(ROOT, 'scripts')
  : ROOT;
const batchSource = fs.readFileSync(path.join(CODE_ROOT, 'qcc_batch3_v2.js'), 'utf8');
const bannerSource = fs.readFileSync(path.join(CODE_ROOT, 'qcc_banner.js'), 'utf8');

function htmlState(state) {
  return '<html><script>window.__INITIAL_STATE__=' + JSON.stringify(state) + ';</script></html>';
}
function searchState(candidates) {
  return htmlState({search:{searchRes:{Result:candidates}}});
}
function firmState(name, keyno, countInfo, extra) {
  return htmlState({company:{companyDetail:Object.assign({
    Name:name, KeyNo:keyno, Status:'存续', CountInfo:countInfo || {}, Partners:[]
  }, extra || {})}});
}
function item(n, name) {
  return {idx:n, rid:'recOFFLINE'+n, name:name || ('离线企业'+n+'有限公司')};
}

async function runBatch(input, handler) {
  const calls = [];
  const context = {
    window: {__batch3:input},
    sessionStorage: {setItem(k,v){ this[k]=v; }},
    fetch: async (url) => {
      calls.push(url);
      const result = await handler(url);
      if (result && result.ok === false) return {ok:false, status:result.status || 403, text:async()=>''};
      return {ok:true, status:200, text:async()=>result};
    }
  };
  vm.createContext(context);
  vm.runInContext(batchSource, context);
  const returned = await context.main();
  return {window:context.window, returned, calls};
}

test('single non-exact candidate never falls through to firm fetch', async () => {
  const old = '东方电气集团大件物流有限公司';
  const run = await runBatch([item(1, old)], async () => searchState([
    {Name:'另一个物流有限公司', KeyNo:'key-other'}
  ]));
  assert.equal(run.window.__batch3Results[0].review_reason, 'name_mismatch');
  assert.equal(run.calls.length, 1);
  assert.equal(run.window.__batch3Results[0].firm, undefined);
});

test('former-name hit becomes pending human rename mapping', async () => {
  const old = '东方电气集团大件物流有限公司';
  const current = '中国物流集团重装物流有限公司';
  const run = await runBatch([item(1, old)], async () => searchState([
    {Name:current, KeyNo:'key-new', FormerName:old}
  ]));
  const row = run.window.__batch3Results[0];
  assert.equal(row.review_reason, 'renamed');
  assert.equal(row.name_mapping.old_name, old);
  assert.equal(row.name_mapping.new_name, current);
  assert.equal(row.name_mapping.status, 'pending_human');
  assert.equal(run.calls.length, 1);
});

test('same-name multiple keyNo candidates are ambiguous', async () => {
  const name = '同名企业有限公司';
  const run = await runBatch([item(1, name)], async () => searchState([
    {Name:name, KeyNo:'key-a'}, {Name:name, KeyNo:'key-b'}
  ]));
  assert.equal(run.window.__batch3Results[0].review_reason, 'multiple_candidates');
  assert.equal(run.calls.length, 1);
});

test('unique exact full-name + keyNo binds and missing counts stay null', async () => {
  const name = '精确企业有限公司';
  const run = await runBatch([item(1, name)], async (url) => {
    if (url.includes('/web/search')) return searchState([{Name:name, KeyNo:'key-exact'}]);
    return firmState(name, 'key-exact', {PropertyClueCount:'999+', RelatedCount:2, EntCreditScore:500});
  });
  const row = run.window.__batch3Results[0];
  assert.equal(row.selected_keyno, 'key-exact');
  assert.equal(row.firm.keyno, 'key-exact');
  assert.equal(row.firm.clueSelf, '999+');
  assert.equal(row.firm.clueRelated, 2);
  assert.equal(row.firm.risk.zx, null);
  assert.equal(row.firm.risk.zhong, null);
  assert.equal(run.calls.length, 2);
  assert.ok(run.window.__saveBatch3Results());
});

test('21 rows fail before any fetch', async () => {
  let calls = 0;
  const context = {window:{__batch3:Array.from({length:21},(_,i)=>item(i+1))}, fetch:async()=>{calls++;}};
  vm.createContext(context);
  vm.runInContext(batchSource, context);
  await assert.rejects(() => context.main(), /hard batch limit is 20/);
  assert.equal(calls, 0);
});

test('exactly 20 rows are accepted without silently slicing', async () => {
  const input = Array.from({length:20},(_,i)=>item(i+1));
  const run = await runBatch(input, async () => searchState([]));
  assert.equal(run.returned.done, true);
  assert.equal(run.window.__batch3Results.length, 20);
  assert.equal(run.calls.length, 20);
  assert.ok(run.window.__batch3Results.every(row => row.review_reason === 'no_result'));
});

test('state drift stops the whole batch after saving evidence', async () => {
  const run = await runBatch([item(1), item(2)], async () => '<html>no initial state</html>');
  assert.equal(run.returned.done, false);
  assert.equal(run.window.__batch3Results.length, 1);
  assert.match(run.window.__batch3Fatal, /state drift/);
  assert.equal(run.calls.length, 1);
});

test('firm-page name drift is rename review, not blind data binding', async () => {
  const old = '东方电气集团大件物流有限公司';
  const current = '中国物流集团重装物流有限公司';
  const run = await runBatch([item(1, old)], async (url) => {
    if (url.includes('/web/search')) return searchState([{Name:old, KeyNo:'key-old'}]);
    return firmState(current, 'key-old', {});
  });
  const row = run.window.__batch3Results[0];
  assert.equal(row.review_reason, 'renamed');
  assert.equal(row.name_mapping.new_name, current);
  assert.equal(row.firm, undefined);
});

test('banner handles 9999+亿 and unrendered is null', async () => {
  const context = {
    document:{body:{innerText:'财产线索 999+ 预估价值 9999+ 亿'}},
    location:{pathname:'/firm/key.html'}
  };
  vm.createContext(context);
  vm.runInContext(bannerSource, context);
  const banner = await context.main();
  assert.equal(banner.n, '999+');
  assert.equal(banner.val, '9999+亿');
  context.document.body.innerText = '页面尚未渲染';
  assert.equal(await context.main(), null);
});

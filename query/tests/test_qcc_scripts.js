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

const ZERO_PACING = {
  minDelayMs: 0, maxDelayMs: 0, microBatchSize: 0, microBatchPauseMs: 0,
  retries: 0, backoffMs: [0]
};

function makeClock() {
  const waits = [];
  return {
    waits,
    setTimeout(fn, ms) { waits.push(ms); if (typeof fn === 'function') fn(); return 0; }
  };
}

async function runBatch(input, handler, options) {
  const opts = options || {};
  const calls = [];
  const clock = makeClock();
  const window = {__batch3: input, __batch3Pacing: opts.pacing || ZERO_PACING};
  if (opts.pacing === null) delete window.__batch3Pacing;  // null = 用脚本内置默认值
  const context = {
    window,
    sessionStorage: {
      store: Object.assign({}, opts.sessionStorage || {}),
      setItem(k,v){ this.store[k]=v; this[k]=v; },
      getItem(k){ return Object.prototype.hasOwnProperty.call(this.store,k) ? this.store[k] : null; }
    },
    setTimeout: clock.setTimeout,
    fetch: async (url) => {
      calls.push(url);
      const result = await handler(url, calls.length);
      if (result && result.ok === false) return {ok:false, status:result.status || 403, text:async()=>result.body || ''};
      return {ok:true, status:200, text:async()=>result};
    }
  };
  vm.createContext(context);
  vm.runInContext(batchSource, context);
  const returned = await context.main();
  return {window: context.window, returned, calls, waits: clock.waits};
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
  const context = {
    window: {__batch3: Array.from({length:21},(_,i)=>item(i+1)), __batch3Pacing: ZERO_PACING},
    setTimeout: makeClock().setTimeout,
    fetch: async()=>{calls++;}
  };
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
  // 2026-12-14: qcc_banner.js 自 12-10 起会读 window.__INITIAL_STATE__，
  // 这个用例原先只给了 document/location，缺 window 直接 ReferenceError。
  const context = {
    document:{body:{innerText:'财产线索 999+ 预估价值 9999+ 亿'}},
    location:{pathname:'/firm/key.html'},
    window:{}
  };
  vm.createContext(context);
  vm.runInContext(bannerSource, context);
  const banner = await context.main();
  assert.equal(banner.n, '999+');
  assert.equal(banner.val, '9999+亿');
  context.document.body.innerText = '页面尚未渲染';
  assert.equal(await context.main(), null);
});

// ---- 2026-12-09 限频根治：节流 / 退避 / 412 立即停 / 微批间隔 ------------

test('default pacing is rate-limit safe (1.2~2.5s per request, 3min per 5 firms)', async () => {
  const run = await runBatch([item(1)], async () => searchState([]), {pacing: null});
  assert.equal(run.returned.pacing.minDelayMs, 1200);
  assert.equal(run.returned.pacing.maxDelayMs, 2500);
  assert.equal(run.returned.pacing.microBatchSize, 5);
  assert.equal(run.returned.pacing.microBatchPauseMs, 180000);
  assert.equal(run.returned.pacing.backoffMs.join(','), '30000,60000,120000');
  // 默认配置下每请求都真的等待过，绝不再出现 53 秒打 40 次的连发。
  assert.equal(run.waits.length, 1);
  assert.ok(run.waits[0] >= 1200 && run.waits[0] <= 2500);
});

test('425 backs off and retries instead of killing the batch', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 3, backoffMs: [30000, 60000, 120000]});
  const run = await runBatch([item(1)], async (url, n) => {
    if (n === 1) return {ok: false, status: 425};
    return searchState([]);
  }, {pacing});
  assert.equal(run.returned.done, true);
  assert.equal(run.window.__batch3Results[0].review_reason, 'no_result');
  assert.equal(run.calls.length, 2);
  assert.equal(run.returned.stats.retries, 1);
  assert.equal(run.returned.stats.throttled, 1);
  assert.ok(run.waits.includes(30000));
});

test('425 exhaustion stops the batch and never hammers', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 2, backoffMs: [30000, 60000]});
  const run = await runBatch([item(1), item(2)], async () => ({ok: false, status: 425}), {pacing});
  assert.equal(run.returned.done, false);
  assert.match(run.returned.fatal, /rate limited http 425/);
  assert.equal(run.calls.length, 3);           // 1 次原始 + 2 次重试，之后停
  assert.equal(run.window.__batch3Results.length, 1);
});

test('412 account-level risk control stops immediately without a single retry', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 3, backoffMs: [30000, 60000, 120000]});
  const run = await runBatch([item(1), item(2)], async () => ({ok: false, status: 412}), {pacing});
  assert.equal(run.returned.done, false);
  assert.match(run.returned.fatal, /412/);
  assert.match(run.returned.fatal, /kind=unknown/);
  assert.equal(run.calls.length, 1);
  assert.equal(run.returned.stats.retries, 0);
});

// ---- 2026-12-14 412 分型：频控型可人工验证后续跑，账号型才停整天 ----

test('412 frequency challenge is classified as frequency, not an account ban', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 3, backoffMs: [30000, 60000, 120000]});
  const run = await runBatch([item(1), item(2)], async () => ({
    ok: false, status: 412,
    body: '<html><title>用户验证</title><body>您的操作过于频繁，验证后再操作</body></html>'
  }), {pacing});
  assert.equal(run.returned.done, false);
  assert.match(run.returned.fatal, /412 kind=frequency/);
  assert.match(run.returned.fatal, /human-verify the captcha/);
  assert.doesNotMatch(run.returned.fatal, /kind=account/);
  assert.equal(run.calls.length, 1);            // 仍然一次都不重试
  assert.equal(run.returned.stats.retries, 0);
});

test('412 account abnormal is classified as account and says stop the whole day', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 3, backoffMs: [30000, 60000, 120000]});
  const run = await runBatch([item(1)], async () => ({
    ok: false, status: 412,
    body: '<html><title>企查查</title><body>账号使用异常，已限制该账号继续访问</body></html>'
  }), {pacing});
  assert.equal(run.returned.done, false);
  assert.match(run.returned.fatal, /412 kind=account/);
  assert.match(run.returned.fatal, /stop the whole day/);
  assert.equal(run.calls.length, 1);
  assert.equal(run.returned.stats.retries, 0);
});

test('412 with an empty body stays unknown and refuses to guess', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {retries: 3});
  const run = await runBatch([item(1)], async () => ({ok: false, status: 412, body: ''}), {pacing});
  assert.match(run.returned.fatal, /412 kind=unknown/);
  assert.equal(run.calls.length, 1);
});

test('micro-batch pause is inserted every N firms', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {microBatchSize: 3, microBatchPauseMs: 1000});
  const input = Array.from({length: 9}, (_, i) => item(i + 1));
  const run = await runBatch(input, async () => searchState([]), {pacing});
  assert.equal(run.window.__batch3Results.length, 9);
  assert.equal(run.returned.stats.requests, 9);
  const pauses = run.waits.filter(ms => ms === 1000);
  assert.equal(pauses.length, 2);              // 第 3、6 家之后各歇一次
});

test('a recent 425 in this session pre-pauses instead of resuming at full speed', async () => {
  const pacing = Object.assign({}, ZERO_PACING, {microBatchPauseMs: 180000, backoffMs: [30000]});
  const recent = JSON.stringify({status: 425, at: Date.now(), url: 'https://www.qcc.com/web/search'});
  const run = await runBatch([item(1)], async () => searchState([]), {
    pacing,
    sessionStorage: {__batch3Rate: recent}
  });
  assert.equal(run.calls.length, 1);
  assert.ok(run.waits.includes(180000), 'expected a 3-minute pre-pause before touching QCC again');
});

test('extracts normalized CreditCode as uscc and rejects placeholders', async () => {
  const name = '统一代码测试有限公司';
  const run = await runBatch([item(1, name)], async (url) => {
    if (url.includes('/web/search')) return searchState([{Name: name, KeyNo: 'k-uscc'}]);
    return firmState(name, 'k-uscc', {LaborCaseCount: 4, MPledgeCount: 2}, {CreditCode: '91500000ma60abc123'});
  });
  const firm = run.window.__batch3Results[0].firm;
  assert.equal(firm.uscc, '91500000MA60ABC123');
  assert.equal(firm.risk.laowu, 4);
  assert.equal(firm.risk.zc, 2);
});


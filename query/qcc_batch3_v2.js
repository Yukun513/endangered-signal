async function main(){
// Batch3 fetcher v4: strict full-name + keyNo binding, null-safe, max 20, rate-limit aware.
// Input: window.__batch3 = [{idx, rid, name}, ...]
// Output: window.__batch3Results; sessionStorage snapshot survives later navigation.
//
// 2026-12-09 根治节流：一批 20 家本来要打 40~60 次请求、53 秒内连发，
// 第 41 次被企查查 425 限频打死。现在默认每请求间隔 1.2~2.5s 抖动，
// 每 microBatchSize 家停 microBatchPauseMs（3 分钟），425/429 指数退避重试，
// 412 立即停批且绝不自动重试；2026-12-14 起 412 按正文分型（kind=frequency 人工验证后
// 续跑同一批 / kind=account 当天停批告警）。可用 window.__batch3Pacing 覆盖。
  const HARD_LIMIT = 20;
  const DEFAULT_PACING = {
    minDelayMs: 1200,        // 每请求前置等待下限
    maxDelayMs: 2500,        // 上限（中间随机抖动，天然不像机器）
    microBatchSize: 5,       // 每 5 家（约 10~11 次请求）放一次长歇
    microBatchPauseMs: 180000,
    retries: 3,              // 425/429 最多重试次数
    backoffMs: [30000, 60000, 120000]
  };
  const pacing = Object.assign({}, DEFAULT_PACING, window.__batch3Pacing || {});
  for (const key of ['minDelayMs', 'maxDelayMs', 'microBatchSize', 'microBatchPauseMs', 'retries']) {
    if (typeof pacing[key] !== 'number' || !Number.isFinite(pacing[key]) || pacing[key] < 0) {
      throw new Error('__batch3Pacing.' + key + ' must be a non-negative number');
    }
  }
  if (!Array.isArray(pacing.backoffMs) || pacing.backoffMs.some(v => typeof v !== 'number' || v < 0)) {
    throw new Error('__batch3Pacing.backoffMs must be an array of non-negative numbers');
  }
  if (!Array.isArray(window.__batch3)) throw new Error('window.__batch3 must be an array');
  if (window.__batch3.length > HARD_LIMIT) throw new Error('hard batch limit is 20; split before collection');
  const limit = (typeof window.__batch3Limit === 'number') ? window.__batch3Limit : window.__batch3.length;
  if (!Number.isInteger(limit) || limit < 0 || limit > HARD_LIMIT || limit > window.__batch3.length) {
    throw new Error('__batch3Limit must be an integer between 0 and min(input length,20)');
  }
  const batch = window.__batch3.slice(0, limit);
  const rids = batch.map(x => x && x.rid);
  if (batch.some(x => !x || !x.rid || !x.name) || new Set(rids).size !== rids.length) {
    throw new Error('each item needs unique rid and non-empty name');
  }

  window.__batch3Results = [];
  window.__batch3Done = false;
  delete window.__batch3Fatal;
  function persist(){
    // Call window.__saveBatch3Results() before every later MCP navigation.
    try { sessionStorage.setItem('__batch3ResultsSnapshot', JSON.stringify(window.__batch3Results)); } catch(e) {}
    return window.__batch3Results;
  }
  window.__saveBatch3Results = persist;
  persist();

  function fatal(message){ return {fatal: String(message).slice(0,300)}; }

  // ---- 412 分型（2026-12-14）------------------------------------------------
  // 实测两种 412 混在一起，处置完全相反，不能再一刀切「停整天」：
  //  kind=frequency 频控型：文案「您的操作过于频繁，验证后再操作」/ 页面标题「用户验证」，
  //    人在浏览器点一次文字点选验证码就放行（12-14 实测约 50 秒恢复，之后 20 家照常跑完）。
  //  kind=account 账号型：「账号使用异常 / 限制该账号继续访问」，重试只会加重，当天必须停。
  // 两种都不自动重试——脚本绝不硬闯；区别只在于人接手之后怎么走。
  const RISK_BODY_LIMIT = 4000;
  const RISK_ACCOUNT = /账号使用异常|账号异常|限制该账号|账号被限制|account[\s\S]{0,20}(?:abnormal|suspend|blocked)/i;
  const RISK_FREQUENCY = /操作过于频繁|过于频繁|验证后再操作|用户验证|captcha|验证码/i;
  function classify412(body){
    const s = String(body == null ? '' : body).slice(0, RISK_BODY_LIMIT);
    const stop = 'stop this batch immediately and do not auto-retry. ';
    if (RISK_ACCOUNT.test(s)) {
      return fatal('http 412 kind=account （账号使用异常）; ' + stop + 'stop the whole day and alert: retrying makes it worse');
    }
    if (RISK_FREQUENCY.test(s)) {
      return fatal('http 412 kind=frequency （操作过于频繁 / 用户验证）; ' + stop + 'human-verify the captcha in the browser, then resume the same batch; this is not an account ban');
    }
    return fatal('http 412 kind=unknown; ' + stop + 'check page_title and challenge text: 「用户验证」= frequency, 「账号使用异常」= account');
  }

  // ---- 节流与限频处理 ----------------------------------------------------
  window.__batch3Stats = {requests: 0, retries: 0, throttled: 0, waits: 0};

  function sleep(ms){
    if (!(ms > 0) || typeof setTimeout !== 'function') return Promise.resolve();
    return new Promise(resolve => setTimeout(resolve, ms));
  }
  function nextDelay(){
    const span = Math.max(1, pacing.maxDelayMs - pacing.minDelayMs + 1);
    const delay = pacing.minDelayMs + Math.floor(Math.random() * span);
    if (delay > 0) window.__batch3Stats.waits++;
    return sleep(delay);
  }
  // 限频证据跨导航保留：刚被 425 过就别马上回到全速。
  function markRateLimit(status, url){
    try {
      sessionStorage.setItem('__batch3Rate', JSON.stringify({
        status: status, at: Date.now(), url: String(url).slice(0, 200)
      }));
    } catch(e) {}
  }
  function recentRateLimit(){
    try {
      const raw = sessionStorage.getItem('__batch3Rate');
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || typeof parsed.at !== 'number') return null;
      return (Date.now() - parsed.at) < 600000 ? parsed : null;  // 10 分钟内算「刚被打过」
    } catch(e) { return null; }
  }

  function parseState(html){
    if (/验证码|安全验证|访问验证|captcha/i.test(html)) return fatal('captcha/access challenge detected');
    const si = html.indexOf('__INITIAL_STATE__');
    if (si < 0) return fatal('state drift: __INITIAL_STATE__ missing');
    const scriptEnd = html.indexOf('</script>', si);
    const eq = html.indexOf('=', si);
    if (scriptEnd < 0 || eq < 0 || eq > scriptEnd) return fatal('state drift: assignment/script boundary missing');
    let s = html.slice(eq + 1, scriptEnd).trim();
    const e2 = s.indexOf('}};(function');
    if (e2 >= 0) s = s.slice(0, e2 + 2);
    else if (s.endsWith(';')) s = s.slice(0, -1);
    try {
      const data = JSON.parse(s);
      if (!data || typeof data !== 'object' || Array.isArray(data)) return fatal('state drift: root is not an object');
      return {data};
    } catch(e) { return fatal('state drift: JSON parse '+String(e).slice(0,100)); }
  }

  const RETRYABLE = {425: true, 429: true};
  async function fetchState(url){
    let attempt = 0;
    for (;;) {
      await nextDelay();
      window.__batch3Stats.requests++;
      let res;
      try { res = await fetch(url, {credentials:'include'}); }
      catch(e) { return fatal('network/access failure: ' + String(e)); }
      if (RETRYABLE[res.status]) {
        window.__batch3Stats.throttled++;
        markRateLimit(res.status, url);
        if (attempt >= pacing.retries) {
          return fatal('rate limited http ' + res.status + ' after ' + attempt + ' retries; stop the batch, do not hammer');
        }
        const wait = pacing.backoffMs[Math.min(attempt, pacing.backoffMs.length - 1)] || 30000;
        window.__batch3Stats.retries++;
        attempt++;
        await sleep(wait);
        continue;
      }
      if (res.status === 412) {
        let body = '';
        try { if (typeof res.text === 'function') body = await res.text(); } catch(e) {}
        return classify412(body);
      }
      if (!res.ok) return fatal('http '+res.status+'; possible login/captcha/permission failure');
      return parseState(await res.text());
    }
  }
  function cleanName(v){ return String(v || '').replace(/<\/?em>/g, '').trim(); }
  function formerNames(x){
    const values = [x.FormerName, x.FormerNames, x.HistoryName, x.HistoryNames, x.OriginalName, x.OldName];
    return values.flatMap(v => Array.isArray(v) ? v : [v]).filter(Boolean).map(cleanName);
  }
  async function searchOne(name){
    const r = await fetchState('https://www.qcc.com/web/search?key=' + encodeURIComponent(name));
    if (r.fatal) return r;
    const container = r.data.search && r.data.search.searchRes;
    if (!container || !Array.isArray(container.Result)) return fatal('state drift: search.searchRes.Result is not an array');
    const cands = container.Result.map(x => ({
      name: cleanName(x.Name),
      keyno: x.KeyNo || x.Unique || null,
      status: x.Status || null,
      formerNames: formerNames(x)
    }));
    return {cands};
  }
  function count(v){
    if (v === undefined || v === null || v === '' || typeof v === 'boolean') return null;
    if (typeof v === 'number') return Number.isFinite(v) && Number.isInteger(v) && v >= 0 ? v : null;
    if (typeof v === 'string' && /^\d+\+?$/.test(v.trim())) return v.trim();
    return null;
  }
  function arrayLength(v){ return Array.isArray(v) ? v.length : null; }
  async function firmOne(keyno, expectedName){
    const r = await fetchState('https://www.qcc.com/firm/' + encodeURIComponent(keyno) + '.html');
    if (r.fatal) return r;
    const cd = r.data.company && r.data.company.companyDetail;
    if (!cd || typeof cd !== 'object') return fatal('state drift: company.companyDetail missing');
    const actualName = cleanName(cd.Name);
    if (actualName !== expectedName) {
      return {renameReview: {old_name: expectedName, new_name: actualName || null, keyno}};
    }
    const actualKeyNo = cd.KeyNo || cd.Unique || keyno;
    if (actualKeyNo !== keyno) return {review: 'keyno_mismatch'};
    const ci = cd.CountInfo || {};
    const related = ci.RelatedCount !== undefined ? ci.RelatedCount : ci.PropertyClueRelatedCount;
    const exceptions = Array.isArray(cd.Exceptions) ? cd.Exceptions.length : count(ci.CIECount);
    const partners = Array.isArray(cd.Partners) ? cd.Partners.slice(0,5).map(p => [
      p.StockName || null, p.StockPercent || null, Array.isArray(p.Tags) ? p.Tags.join('/') : null
    ]) : null;
    const cleanUscc = (v) => {
      const s = String(v || '').trim().toUpperCase();
      return /^[0-9A-Z]{15,20}$/.test(s) ? s : null;
    };
    return {firm: {
      keyno, name: actualName, uscc: cleanUscc(cd.CreditCode || cd.CreditNo),
      status: cd.Status || null, score: count(ci.EntCreditScore),
      regcap: cd.RegistCapi || null,
      clueSelf: count(ci.PropertyClueCount), clueRelated: count(related),
      PropertyClueCount: count(ci.PropertyClueCount), RelatedCount: count(related),
      risk: {
        zx: count(ci.ZhiXingCount), zhong: count(ci.EndExecutionCaseCount),
        shi: count(ci.ShiXinCount), xian: count(ci.SumptuaryObjCount),
        po: count(ci.BankruptcyBeApplyCount), jyyc: exceptions,
        laowu: count(ci.LaborCaseCount), zc: count(ci.MPledgeCount),
        qian: count(ci.QSGGCount), dongjie: arrayLength(cd.MPledge)
      },
      partners
    }};
  }

  const recent = recentRateLimit();
  if (recent && batch.length > 0) {
    // 上一次会话刚被限频：先按下限等一轮长歇，别一上来就续命式硬闯。
    await sleep(Math.max(pacing.microBatchPauseMs, pacing.backoffMs[0] || 0));
  }

  let processed = 0;
  for (const item of batch) {
    if (processed > 0 && pacing.microBatchSize > 0 && processed % pacing.microBatchSize === 0) {
      await sleep(pacing.microBatchPauseMs);
    }
    processed++;
    const out = {idx:item.idx, rid:item.rid, name:item.name};
    const sr = await searchOne(item.name);
    if (sr.fatal) {
      out.fatal = sr.fatal;
      window.__batch3Results.push(out); persist();
      window.__batch3Fatal = sr.fatal;
      break;
    }
    out.cands = sr.cands;
    const exact = sr.cands.filter(c => c.name === item.name && c.keyno);
    if (exact.length === 1) {
      out.selected_keyno = exact[0].keyno;
      // 2026-12-10 两请求模式：window.__batch3SearchOnly=true 时不再单独 fetch firm，
      // 公司数据改由导航后的 qcc_banner.js 从页面 __INITIAL_STATE__ 补齐。
      if (window.__batch3SearchOnly === true) {
        out.needs_page = true;
      } else {
      const f = await firmOne(exact[0].keyno, item.name);
      if (f.fatal) {
        out.fatal = f.fatal;
        window.__batch3Results.push(out); persist();
        window.__batch3Fatal = f.fatal;
        break;
      } else if (f.renameReview) {
        out.review_reason = 'renamed';
        out.name_mapping = f.renameReview;
      } else if (f.review) {
        out.review_reason = f.review;
      } else {
        out.firm = f.firm;
      }
      }
    } else if (exact.length > 1) {
      out.review_reason = 'multiple_candidates';
      out.ambiguous = true;
    } else if (sr.cands.length === 0) {
      out.review_reason = 'no_result';
    } else if (sr.cands.some(c => c.formerNames.includes(item.name))) {
      const candidate = sr.cands.find(c => c.formerNames.includes(item.name));
      out.review_reason = 'renamed';
      out.name_mapping = {old_name:item.name, new_name:candidate.name, keyno:candidate.keyno, status:'pending_human'};
    } else if (sr.cands.length > 1) {
      out.review_reason = 'multiple_candidates';
      out.ambiguous = true;
    } else {
      // A single non-exact candidate is NOT a fallback match.
      out.review_reason = 'name_mismatch';
    }
    window.__batch3Results.push(out);
    persist();
  }
  window.__batch3Done = !window.__batch3Fatal;
  persist();
  return {
    done: window.__batch3Done,
    count: window.__batch3Results.length,
    fatal: window.__batch3Fatal || null,
    stats: window.__batch3Stats,
    pacing
  };
}

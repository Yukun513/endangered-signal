async function main(){
// Batch3 fetcher v3: strict full-name + keyNo binding, null-safe, max 20.
// Input: window.__batch3 = [{idx, rid, name}, ...]
// Output: window.__batch3Results; sessionStorage snapshot survives later navigation.
  const HARD_LIMIT = 20;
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
  async function fetchState(url){
    let res;
    try { res = await fetch(url, {credentials:'include'}); }
    catch(e) { return fatal('network/access failure: ' + String(e)); }
    if (!res.ok) return fatal('http '+res.status+'; possible login/captcha/permission failure');
    const html = await res.text();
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
    return {firm: {
      keyno, name: actualName, status: cd.Status || null, score: count(ci.EntCreditScore),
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

  for (const item of batch) {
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
  return {done:window.__batch3Done, count:window.__batch3Results.length, fatal:window.__batch3Fatal || null};
}

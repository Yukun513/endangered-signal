async function main(){
// Run on one already-bound firm page. Unrendered banner is null, never zero.
// Before navigate to this page, call window.__saveBatch3Results() and save the
// returned window.__batch3Results through evaluate_script(filePath=...).
//
// 2026-12-10 合并采集：导航后的页面里 __INITIAL_STATE__.company.companyDetail
// 与单独 fetch 得到的公司数据完全同源，所以这里一次把「横幅 + 公司数据」都取回，
// 让每家从 3 次请求（search + firm fetch + 导航）降到 2 次（search + 导航）。
  const count = (v) => {
    if (v === undefined || v === null || v === '' || typeof v === 'boolean') return null;
    if (typeof v === 'number') return Number.isFinite(v) && Number.isInteger(v) && v >= 0 ? v : null;
    if (typeof v === 'string' && /^\d+\+?$/.test(v.trim())) return v.trim();
    return null;
  };
  const cleanName = (v) => String(v || '').replace(/<\/?em>/g, '').trim();
  const cleanUscc = (v) => {
    const s = String(v || '').trim().toUpperCase();
    return /^[0-9A-Z]{15,20}$/.test(s) ? s : null;
  };
  const text = document.body && document.body.innerText;
  if (!text) return null;
// Units: 万/亿 see the common banners; 元 appears on micro-amount firms (e.g. 线索 92 预估价值4300 元).
  const banner = text.match(/线索\s*(\d+\+?)\s*预估价值\s*(\d+(?:\.\d+)?\s*\+?\s*(?:万|亿|元)?)/);
  const st = window.__INITIAL_STATE__ || {};
  const cd = st.company && st.company.companyDetail;
  const pageKeyno = (location.pathname.match(/\/firm\/([^.\/]+)\.html/) || [])[1] || null;
  if (!cd || typeof cd !== 'object') {
    return banner ? {n: banner[1], val: banner[2].replace(/\s+/g, ''), keyno: pageKeyno} : null;
  }
  const ci = cd.CountInfo || {};
  const related = ci.RelatedCount !== undefined ? ci.RelatedCount : ci.PropertyClueRelatedCount;
  const exceptions = Array.isArray(cd.Exceptions) ? cd.Exceptions.length : count(ci.CIECount);
  const keyno = cd.KeyNo || cd.Unique || pageKeyno;
  const firm = {
    keyno, name: cleanName(cd.Name), uscc: cleanUscc(cd.CreditCode || cd.CreditNo),
    status: cd.Status || null, score: count(ci.EntCreditScore),
    regcap: cd.RegistCapi || null,
    clueSelf: count(ci.PropertyClueCount), clueRelated: count(related),
    PropertyClueCount: count(ci.PropertyClueCount), RelatedCount: count(related),
    risk: {
      zx: count(ci.ZhiXingCount), zhong: count(ci.EndExecutionCaseCount),
      shi: count(ci.ShiXinCount), xian: count(ci.SumptuaryObjCount),
      po: count(ci.BankruptcyBeApplyCount), jyyc: exceptions,
      laowu: count(ci.LaborCaseCount), zc: count(ci.MPledgeCount),
      qian: count(ci.QSGGCount), dongjie: Array.isArray(cd.MPledge) ? cd.MPledge.length : null
    },
    partners: Array.isArray(cd.Partners) ? cd.Partners.slice(0, 5).map(p => [
      p.StockName || null, p.StockPercent || null, Array.isArray(p.Tags) ? p.Tags.join('/') : null
    ]) : null
  };
  return {
    n: banner ? banner[1] : null,
    val: banner ? banner[2].replace(/\s+/g, '') : null,
    keyno,
    firm
  };
}

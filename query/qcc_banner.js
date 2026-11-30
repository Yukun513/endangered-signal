async function main(){
// Run on one already-bound firm page. Unrendered banner is null, never zero.
// Before navigate to this page, call window.__saveBatch3Results() and save the
// returned window.__batch3Results through evaluate_script(filePath=...).
  const text = document.body && document.body.innerText;
  if (!text) return null;
  const banner = text.match(/线索\s*(\d+\+?)\s*预估价值\s*(\d+(?:\.\d+)?\s*\+?\s*(?:万|亿)?)/);
  if (!banner) return null;
  return {
    n: banner[1],
    val: banner[2].replace(/\s+/g, ''),
    keyno: (location.pathname.match(/\/firm\/([^.\/]+)\.html/) || [])[1] || null
  };
}

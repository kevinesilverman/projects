// Madison ETF holdings pull, run by .github/workflows/etf-holdings.yml.
// Fetches published holdings for the Vanguard funds below and writes one CSV per fund plus a
// combined ticker list into ./out, uploaded as a workflow artifact. ETF holdings are public
// fund disclosures (no client data). Nothing is committed to this repo.
const fs = require('fs');
const FUNDS = [
  // core
  'VOO', 'VTI', 'VUG', 'VTV', 'VO', 'VB', 'VBR', 'VIG', 'VYM', 'MGK', 'VV', 'VXF',
  // Russell series (benchmark stand-ins)
  'VONE', 'VONV', 'VONG', 'VTWO', 'VTWV', 'VTWG', 'VTHR',
  // sectors
  'VGT', 'VHT', 'VFH', 'VDE', 'VIS', 'VCR', 'VDC', 'VPU', 'VOX', 'VAW', 'VNQ'
];
const UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const today = new Date().toISOString().slice(0, 10);
fs.mkdirSync('out/holdings', { recursive: true });

async function get(url) {
  for (let a = 0; a < 3; a++) {
    try {
      const r = await fetch(url, { headers: { 'User-Agent': UA, 'Accept': 'application/json' }, signal: AbortSignal.timeout(45000) });
      if (r.ok) return await r.json();
      console.log('  http', r.status);
    } catch (e) { console.log('  network error'); }
    await sleep(3000 * (a + 1));
  }
  return null;
}
function findRows(j) {   // first array of objects that look like holdings
  let best = null;
  (function walk(o) {
    if (best || !o || typeof o !== 'object') return;
    if (Array.isArray(o)) { if (o.length && typeof o[0] === 'object' && ('ticker' in o[0] || 'longName' in o[0] || 'symbol' in o[0])) { best = o; return; } o.forEach(walk); return; }
    Object.values(o).forEach(walk);
  })(j);
  return best || [];
}
const pick = (o, ...k) => { for (const x of k) if (o[x] != null && o[x] !== '') return o[x]; return ''; };
const q = v => { v = String(v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };

(async () => {
  const union = {}, summary = [];
  let firstKeys = true;
  for (const f of FUNDS) {
    const rows = []; let asOf = '';
    for (let start = 1; start < 20000; start += 500) {
      const j = await get(`https://investor.vanguard.com/investment-products/etfs/profile/api/${f}/portfolio-holding/stock?start=${start}&count=500`);
      if (!j) break;
      if (firstKeys) { console.log('response keys:', Object.keys(j).join(',')); firstKeys = false; }
      asOf = asOf || pick(j, 'asOfDate', 'effectiveDate', 'date');
      const page = findRows(j);
      if (firstKeys === false && rows.length === 0 && page[0]) console.log('row keys:', Object.keys(page[0]).join(','));
      rows.push(...page);
      if (page.length < 500) break;
      await sleep(800);
    }
    const out = [['Fund', 'As of', 'Ticker', 'Name', 'Weight %', 'Shares', 'Market value', 'CUSIP', 'ISIN', 'Sector']];
    rows.forEach(r => {
      const t = String(pick(r, 'ticker', 'symbol')).trim().toUpperCase();
      out.push([f, asOf, t, pick(r, 'longName', 'shortName', 'name'), pick(r, 'percentWeight', 'weight'), pick(r, 'sharesHeld', 'shares'),
        pick(r, 'marketValue', 'marketValueAmount'), pick(r, 'cusip'), pick(r, 'isin'), pick(r, 'sectorName', 'sector', 'secMainType')]);
      if (t) { union[t] = union[t] || { name: pick(r, 'longName', 'shortName', 'name'), funds: [] }; union[t].funds.push(f); }
    });
    fs.writeFileSync(`out/holdings/${f}_holdings_${today}.csv`, out.map(r => r.map(q).join(',')).join('\n'));
    summary.push([f, asOf, rows.length]);
    console.log(f, 'holdings:', rows.length);
    await sleep(1500);
  }
  const u = [['Ticker', 'Name', 'Fund count', 'Funds']].concat(Object.keys(union).sort().map(t => [t, union[t].name, union[t].funds.length, union[t].funds.join(' ')]));
  fs.writeFileSync(`out/Vanguard_holdings_ticker_union_${today}.csv`, u.map(r => r.map(q).join(',')).join('\n'));
  fs.writeFileSync(`out/Vanguard_holdings_summary_${today}.csv`, [['Fund', 'As of', 'Holdings']].concat(summary).map(r => r.map(q).join(',')).join('\n'));
  console.log('unique tickers:', Object.keys(union).length);
  if (!summary.some(s => s[2] > 0)) { console.log('No holdings returned'); process.exit(1); }
})();

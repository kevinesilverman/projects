// Madison ETF holdings pull, run by .github/workflows/etf-holdings.yml.
// Source: each fund's latest SEC Form N-PORT-P (official, same SEC-first rule as the SEC master pull).
// Writes one CSV per fund plus a combined ticker list into ./out, uploaded as a workflow artifact.
// ETF holdings are public fund disclosures (no client data). Nothing is committed to this repo.
const fs = require('fs');
const FUNDS = (process.env.FUNDS || [
  'VOO', 'VTI', 'VUG', 'VTV', 'VO', 'VB', 'VBR', 'VIG', 'VYM', 'MGK', 'VV', 'VXF',
  'VONE', 'VONV', 'VONG', 'VTWO', 'VTWV', 'VTWG', 'VTHR',
  'VGT', 'VHT', 'VFH', 'VDE', 'VIS', 'VCR', 'VDC', 'VPU', 'VOX', 'VAW', 'VNQ'
].join(',')).split(',').map(s => s.trim()).filter(Boolean);
const UA = 'Madison Partners LC research kevin.e.silverman@gmail.com';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const today = new Date().toISOString().slice(0, 10);
fs.mkdirSync('out/holdings', { recursive: true });

async function get(url, type) {
  for (let a = 0; a < 3; a++) {
    try {
      const r = await fetch(url, { headers: { 'User-Agent': UA, 'Accept-Encoding': 'gzip, deflate' }, signal: AbortSignal.timeout(60000) });
      if (r.ok) return type === 'json' ? r.json() : r.text();
      console.log('  http', r.status);
      if (r.status === 404) return null;
    } catch (e) { console.log('  network error'); }
    await sleep(2000 * (a + 1));
  }
  return null;
}
const tag = (s, t) => { const m = s.match(new RegExp('<' + t + '[^>]*>([\\s\\S]*?)</' + t + '>')); return m ? m[1].trim() : ''; };
const attr = (s, t) => { const m = s.match(new RegExp('<' + t + '\\s+value="([^"]*)"')); return m ? m[1].trim() : ''; };
const norm = s => ' ' + String(s).toUpperCase().replace(/&AMP;/g, '&').replace(/[^A-Z0-9& ]/g, ' ')
  .replace(/\b(INCORPORATED|INC|CORPORATION|CORP|COMPANY|CO|LTD|LIMITED|PLC|HOLDINGS?|GROUP|THE|CLASS [A-Z]|CL [A-Z]|NV|SA|AG|LP|LLC|REIT|TRUST)\b/g, ' ')
  .replace(/\s+/g, ' ').trim() + ' ';
const q = v => { v = String(v == null ? '' : v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };


// Latest N-PORT-P for one fund series: walk the trust's recent N-PORT-P filings (newest first)
// and read each small filing header until its SERIES-ID matches.
const subCache = {}, hdrCache = {};
async function latestNport(cik, series) {
  if (!subCache[cik]) subCache[cik] = await get(`https://data.sec.gov/submissions/CIK${String(cik).padStart(10, '0')}.json`, 'json');
  const r = subCache[cik] && subCache[cik].filings && subCache[cik].filings.recent;
  if (!r) return null;
  for (let i = 0; i < r.form.length; i++) {
    if (r.form[i] !== 'NPORT-P') continue;
    const acc = r.accessionNumber[i];
    if (!(acc in hdrCache)) {
      await sleep(150);
      const h = await get(`https://www.sec.gov/Archives/edgar/data/${cik}/${acc.replace(/-/g, '')}/${acc}.hdr.sgml`, 'text');
      hdrCache[acc] = h ? (h.match(/<SERIES-ID>\s*(S\d+)/g) || []).map(x => x.replace(/<SERIES-ID>\s*/, '')) : [];
    }
    if (hdrCache[acc].includes(series)) return acc;
  }
  return null;
}

(async () => {
  const mf = await get('https://www.sec.gov/files/company_tickers_mf.json', 'json');
  const co = await get('https://www.sec.gov/files/company_tickers.json', 'json');
  if (!mf || !co) { console.log('SEC ticker files unavailable'); process.exit(1); }
  const fundMap = {}; mf.data.forEach(r => { fundMap[String(r[3]).toUpperCase()] = { cik: r[0], series: r[1] }; });
  const byName = {}; Object.values(co).forEach(x => { const k = norm(x.title); if (!byName[k]) byName[k] = x.ticker.toUpperCase(); });
  const tickerSet = new Set(Object.values(co).map(x => x.ticker.toUpperCase()));

  const union = {}, summary = [], all = [['Fund', 'As of', 'Ticker', 'Name', 'Weight %', 'Shares', 'Value USD', 'Asset category', 'Country', 'CUSIP']];
  let showed = false;
  for (const f of FUNDS) {
    const id = fundMap[f];
    if (!id) { console.log(f, 'not in SEC fund ticker file'); summary.push([f, '', '', 0, 0]); continue; }
    const acc = await latestNport(id.cik, id.series);
    if (!acc) { console.log(f, 'no N-PORT filing found'); summary.push([f, '', '', 0, 0]); continue; }
    await sleep(300);
    const xml = await get(`https://www.sec.gov/Archives/edgar/data/${id.cik}/${acc.replace(/-/g, '')}/primary_doc.xml`, 'text');
    if (!xml) { console.log(f, 'N-PORT document not found'); summary.push([f, acc, '', 0, 0]); continue; }
    const asOf = tag(xml, 'repPdDate') || tag(xml, 'repPdEnd');
    const netAssets = Number(tag(xml, 'netAssets')) || 0;
    const blocks = xml.split('<invstOrSec>').slice(1).map(b => b.split('</invstOrSec>')[0]);
    if (!showed && blocks[0]) { console.log('holding fields:', (blocks[0].match(/<([a-zA-Z]+)[\s>]/g) || []).map(x => x.replace(/[<\s>]/g, '')).filter((v, i, a) => a.indexOf(v) === i).join(',')); showed = true; }
    const out = [['Fund', 'As of', 'Ticker', 'Ticker source', 'Name', 'Title', 'Weight %', 'Shares', 'Value USD', 'CUSIP', 'ISIN', 'LEI', 'Asset category', 'Country']];
    let matched = 0;
    blocks.forEach(b => {
      const name = tag(b, 'name'), title = tag(b, 'title');
      let t = (attr(b, 'ticker') || '').toUpperCase(), src = t ? 'N-PORT' : '';
      if (t && !tickerSet.has(t) && tickerSet.has(t.replace('.', '-'))) t = t.replace('.', '-');
      if (!t) { const m = byName[norm(name)] || byName[norm(title)]; if (m) { t = m; src = 'name match'; } }
      if (t) matched++;
      out.push([f, asOf, t, src, name, title, tag(b, 'pctVal'), tag(b, 'balance'), tag(b, 'valUSD'), tag(b, 'cusip'), attr(b, 'isin'), tag(b, 'lei'), tag(b, 'assetCat'), tag(b, 'invCountry')]);
      all.push([f, asOf, t, name, tag(b, 'pctVal'), tag(b, 'balance'), tag(b, 'valUSD'), tag(b, 'assetCat'), tag(b, 'invCountry'), tag(b, 'cusip')]);
      if (t && tag(b, 'assetCat') === 'EC') { union[t] = union[t] || { name, funds: [] }; union[t].funds.push(f); }
    });
    fs.writeFileSync(`out/holdings/${f}_holdings_${asOf || today}.csv`, out.map(r => r.map(q).join(',')).join('\n'));
    summary.push([f, acc, asOf, blocks.length, matched, netAssets]);
    console.log(f, 'as of', asOf, 'holdings:', blocks.length, 'with ticker:', matched);
    await sleep(500);
  }
  const u = [['Ticker', 'Name', 'Fund count', 'Funds']].concat(Object.keys(union).sort().map(t => [t, union[t].name, union[t].funds.length, union[t].funds.join(' ')]));
  fs.writeFileSync(`out/Vanguard_holdings_ticker_union_${today}.csv`, u.map(r => r.map(q).join(',')).join('\n'));
  fs.writeFileSync(`out/Vanguard_holdings_summary_${today}.csv`, [['Fund', 'N-PORT accession', 'As of', 'Holdings', 'With ticker', 'Net assets']].concat(summary).map(r => r.map(q).join(',')).join('\n'));
  // One combined file (all funds, the columns a dashboard needs) for the Madison ETF Holdings sheet.
  fs.writeFileSync('out/Vanguard_holdings_all_funds.csv', all.map(r => r.map(q).join(',')).join('\n'));
  console.log('unique equity tickers:', Object.keys(union).length, 'combined rows:', all.length - 1);
  if (!summary.some(s => s[3] > 0)) process.exit(1);
})();

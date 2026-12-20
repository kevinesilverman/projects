// Madison SEC Master Data: one-time build of the fixed history archive (Kevin, 19 Dec 2026).
// The live sheet holds periods ending 2016 on and refreshes nightly; this builds every Q, FY and
// balance-sheet point from the start of SEC XBRL data (about 2009-2011) to the end of 2015, for a separate
// archive spreadsheet that is loaded once and then used only as a lookup.
// Run by .github/workflows/sec-archive.yml. This repo is public: the log prints counts only, and the CSV
// (which lists the Universe tickers) leaves the runner only encrypted to the requester's public key.
process.env.SEC_SINCE = process.env.SEC_SINCE || '2009-01-01';
process.env.SEC_UNTIL = process.env.SEC_UNTIL || '2016-01-01';
const fs = require('fs');
const { buildCompany_, DATA_HDR } = require('./build.js');

const HOOK = process.env.SEC_WEBAPP;
const UA = 'Madison Partners LC research kevin.e.silverman@gmail.com';
const OUT = process.env.OUT || 'archive.csv';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const pad = c => ('0000000000' + c).slice(-10);
const q = v => { v = String(v == null ? '' : v); return /[",\n]/.test(v) ? '"' + v.replace(/"/g, '""') + '"' : v; };

async function sec(url) {
  for (let a = 0; a < 3; a++) {
    let r; try { r = await fetch(url, { headers: { 'User-Agent': UA, 'Accept-Encoding': 'gzip, deflate' }, signal: AbortSignal.timeout(45000) }); } catch (e) { await sleep(2000 * (a + 1)); continue; }
    if (r.ok) return r.json();
    if (r.status === 404) return null;
    await sleep(2000 * (a + 1));
  }
  throw new Error('SEC request failed');
}

(async () => {
  if (!HOOK) throw new Error('SEC_WEBAPP secret is not set');
  const cfg = await (await fetch(HOOK, { redirect: 'follow', signal: AbortSignal.timeout(120000) })).json();
  const tickers = await sec('https://www.sec.gov/files/company_tickers.json');
  const map = {}; Object.values(tickers).forEach(x => { map[x.ticker.toUpperCase()] = String(x.cik_str); });
  const out = fs.createWriteStream(OUT);
  out.write(DATA_HDR.join(',') + '\n');
  let ok = 0, bad = 0, rows = 0, first = '9999';
  for (const u of cfg.universe) {
    const cik = u.cik || map[u.t] || map[u.t.replace('.', '-')] || '';
    try {
      if (!cik) throw new Error('no cik');
      const j = await sec(`https://data.sec.gov/api/xbrl/companyfacts/CIK${pad(cik)}.json`);
      if (!j) throw new Error('no facts');
      const res = buildCompany_(u.t, j, cfg.fields);
      res.rows.forEach(r => { out.write(r.map(q).join(',') + '\n'); if (r[4] < first) first = r[4]; });
      ok++; rows += res.rows.length;
    } catch (e) { bad++; }
    await sleep(300);
  }
  await new Promise(r => out.end(r));
  console.log(`archive ${process.env.SEC_SINCE} to ${process.env.SEC_UNTIL}: companies ok ${ok}, errors ${bad}, rows ${rows}, earliest period end ${first}`);
})().catch(e => { console.error('run failed:', e.message); process.exit(1); });

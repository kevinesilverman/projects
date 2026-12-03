// Madison SEC Master Data: nightly pull, run by .github/workflows/sec-master.yml.
// SEC refuses requests from Google's servers, so GitHub fetches the filings and posts the results
// into the sheet through its Apps Script web app. Nothing is stored in this repo, and the log prints
// counts only, never tickers (this repo is public).
const { buildCompany_ } = require('./build.js');

const HOOK = process.env.SEC_WEBAPP;   // web app URL ending in ?key=...
const UA = 'Madison Partners LC research kevin.e.silverman@gmail.com';
const sleep = ms => new Promise(r => setTimeout(r, ms));
const pad = c => ('0000000000' + c).slice(-10);

async function sec(url) {
  for (let a = 0; a < 3; a++) {
    let r; try { r = await fetch(url, { headers: { 'User-Agent': UA, 'Accept-Encoding': 'gzip, deflate' }, signal: AbortSignal.timeout(45000) }); } catch (e) { await sleep(2000 * (a + 1)); continue; }
    if (r.ok) return r.json();
    if (r.status === 404) return null;
    await sleep(2000 * (a + 1));
  }
  throw new Error('SEC request failed');
}
async function hook(body) {   // up to 3 tries, 2 minutes each
  let last = '';
  for (let a = 0; a < 3; a++) {
    try {
      const r = await fetch(HOOK, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), redirect: 'follow', signal: AbortSignal.timeout(120000) });
      const t = await r.text();
      if (r.ok && t.startsWith('ok')) return t;
      last = 'sheet refused: ' + r.status + ' ' + t.slice(0, 120);
    } catch (e) { last = 'sheet timeout or network error'; }
    await sleep(5000 * (a + 1));
  }
  throw new Error(last);
}

(async () => {
  if (!HOOK) throw new Error('SEC_WEBAPP secret is not set');
  const cfg = await (await fetch(HOOK, { redirect: 'follow', signal: AbortSignal.timeout(120000) })).json();   // { universe:[{t,cik}], fields:[...] }
  const tickers = await sec('https://www.sec.gov/files/company_tickers.json');
  const map = {}; Object.values(tickers).forEach(x => { map[x.ticker.toUpperCase()] = String(x.cik_str); });

  await hook({ op: 'start' });
  let ok = 0, bad = 0, rows = 0;
  for (const u of cfg.universe) {
    const cik = u.cik || map[u.t] || map[u.t.replace('.', '-')] || '';
    try {
      if (!cik) throw new Error('ticker not found in SEC company_tickers.json');
      const j = await sec(`https://data.sec.gov/api/xbrl/companyfacts/CIK${pad(cik)}.json`);
      if (!j) throw new Error('no XBRL facts on file');
      const res = buildCompany_(u.t, j, cfg.fields);
      for (let i = 0; i < res.rows.length || i === 0; i += 4000)   // keep each post well under Apps Script limits
        await hook({ op: 'company', t: u.t, cik, name: j.entityName, rows: res.rows.slice(i, i + 4000), latest: i === 0 ? res.latest : null, first: i === 0 });
      ok++; rows += res.rows.length;
    } catch (e) {
      bad++;
      await hook({ op: 'error', t: u.t, cik, note: String(e.message || e).slice(0, 300) }).catch(() => {});
    }
    await sleep(300);   // SEC asks for under 10 requests a second
  }
  await hook({ op: 'done', ok, bad, rows });
  console.log(`companies ok ${ok}, errors ${bad}, data rows ${rows}`);
})().catch(e => { console.error('run failed:', e.message); process.exit(1); });

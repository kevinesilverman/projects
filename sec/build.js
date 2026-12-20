// Madison SEC Master Data: pure build logic (no Google services). Used by sec/pull.js in GitHub Actions.
// Turns one SEC companyfacts JSON into Data rows and one Latest row, using the Field Map from the sheet.
// Window of period-end dates to store: SINCE <= end < UNTIL. The live sheet holds 2016 on; the fixed
// archive spreadsheet (sec/archive.js) holds the earlier years. Override with env vars for the archive run.
var SINCE = (typeof process !== 'undefined' && process.env.SEC_SINCE) || '2016-01-01';
var UNTIL = (typeof process !== 'undefined' && process.env.SEC_UNTIL) || '9999-12-31';
// Half-year and nine-month points are used to derive quarters but not stored (Kevin, 19 Dec 2026).
var STORE = { Q: 1, FY: 1, I: 1 };
var FORMS = {'10-K':1,'10-Q':1,'10-K/A':1,'10-Q/A':1,'10-KT':1,'20-F':1,'40-F':1};
var DATA_HDR = ['Ticker','Item','Period','Start','End','Value','Unit','Tag','Form','FY','FP','Filed','Accession','Derived'];

function buildCompany_(ticker, j, F) {
  var rows = [], S = {};
  F.forEach(function(f) {
    var s = series_(j, f);
    S[f.item] = s;
    s.forEach(function(r) {
      if (!STORE[r.p] || r.end < SINCE || r.end >= UNTIL) return;
      rows.push([ticker, f.item, r.p, r.start || '', r.end, r.val, r.unit, r.tag, r.form || '', r.fy || '', r.fp || '', r.filed || '', r.accn || '', r.derived ? 'Y' : '']);
    });
  });
  return { rows: rows, latest: latest_(S) };
}

// One tag's points keyed by period|start|end (latest filing wins within the tag).
function tagPoints_(j, tg, f) {
  var ns = 'us-gaap', name = tg, res = {};
  if (tg.indexOf(':') > 0) { ns = tg.split(':')[0]; name = tg.split(':')[1]; }
  var node = j.facts && j.facts[ns] && j.facts[ns][name];
  if (!node || !node.units) return res;
  var unitKey = node.units[f.unit] ? f.unit : Object.keys(node.units)[0];
  node.units[unitKey].forEach(function(x) {
    if (ns != 'dei' && !FORMS[x.form]) return;
    if (x.end < HISTORY_FROM || x.end >= UNTIL) return;
    var p = period_(x, f.kind);
    if (!p) return;
    var key = p + '|' + (x.start || '') + '|' + x.end;
    var cur = res[key];
    if (!cur || x.filed > cur.filed)
      res[key] = { p: p, start: x.start, end: x.end, val: x.val, unit: unitKey, tag: ns + ':' + name, form: x.form, fy: x.fy, fp: x.fp, filed: x.filed, accn: x.accn };
  });
  return res;
}
// A Field Map tag written "A+B" is the sum of A and B, used only for periods where every part is reported
// (e.g. Cash = cash + short-term investments). Plain tags still go in priority order after it.
function sumPoints_(j, tg, f) {
  var parts = tg.split('+').map(function(t){ return t.trim(); }).filter(Boolean);
  var maps = parts.map(function(t){ return tagPoints_(j, t, f); }), res = {};
  Object.keys(maps[0]).forEach(function(k) {
    if (!maps.every(function(m){ return m[k]; })) return;
    var base = maps[0][k], c = {};
    Object.keys(base).forEach(function(a){ c[a] = base[a]; });
    c.val = maps.reduce(function(a, m){ return a + Number(m[k].val); }, 0);
    c.tag = maps.map(function(m){ return m[k].tag; }).join('+');
    maps.forEach(function(m){ if (m[k].filed > c.filed) { c.filed = m[k].filed; c.form = m[k].form; c.accn = m[k].accn; c.fy = m[k].fy; c.fp = m[k].fp; } });
    res[k] = c;
  });
  return res;
}
function period_(x, kind) {
  if (kind == 'instant' || !x.start) return 'I';
  var days = (Date.parse(x.end) - Date.parse(x.start)) / 864e5;
  return days >= 80 && days <= 100 ? 'Q' : days >= 170 && days <= 190 ? 'H' : days >= 260 && days <= 290 ? '9M' : days >= 350 && days <= 380 ? 'FY' : null;
}
// Read a year before SINCE so year-to-date quarters at the start of the window can still be derived.
var HISTORY_FROM = (function(){ var y = Number(SINCE.slice(0, 4)) - 1; return y + SINCE.slice(4); })();

function series_(j, f) {
  var out = {}, kind = f.kind;
  f.tags.forEach(function(tg, pri) {
    var pts = tg.indexOf('+') > 0 ? sumPoints_(j, tg, f) : tagPoints_(j, tg, f);
    Object.keys(pts).forEach(function(key) {
      var cand = pts[key], p = cand.p;
      if (kind != 'instant' && p == 'I') return;
      cand.pri = pri;
      var cur = out[key];
      if (!cur || pri < cur.pri || (pri == cur.pri && cand.filed > cur.filed)) out[key] = cand;
    });
  });
  var list = Object.keys(out).map(function(k){ return out[k]; });
  if (kind == 'flow') list = list.concat(deriveQuarters_(list));
  list.sort(function(a, b){ return a.end < b.end ? -1 : a.end > b.end ? 1 : (a.p < b.p ? -1 : 1); });
  return list;
}

// Q = YTD(n) - YTD(n-1) where both share the same fiscal-year start. Fills Q2/Q3/Q4 the filer only reports year-to-date.
function deriveQuarters_(list) {
  var byStart = {}, haveQ = {}, out = [];
  list.forEach(function(r){ if (r.p == 'Q') haveQ[r.end] = true; (byStart[r.start] = byStart[r.start] || []).push(r); });
  Object.keys(byStart).forEach(function(st) {
    var g = byStart[st].sort(function(a,b){ return a.end < b.end ? -1 : 1; });
    for (var k = 1; k < g.length; k++) {
      var cur = g[k], prev = g[k-1];
      if (haveQ[cur.end] || cur.p == 'Q') continue;
      var gap = (Date.parse(cur.end) - Date.parse(prev.end)) / 864e5;
      if (gap < 80 || gap > 100) continue;
      var s = new Date(Date.parse(prev.end) + 864e5).toISOString().slice(0, 10);
      out.push({ p: 'Q', start: s, end: cur.end, val: cur.val - prev.val, unit: cur.unit, tag: cur.tag, form: cur.form, fy: cur.fy, fp: cur.fp == 'FY' ? 'Q4' : cur.fp, filed: cur.filed, accn: cur.accn, derived: true });
      haveQ[cur.end] = true;
    }
  });
  return out;
}

// ---------- latest metrics ----------
var LATEST_HDR = ['Ticker','CIK','Company','Latest quarter end','Latest form','Filed','Accession',
  'Revenue TTM','Revenue TTM yr ago','Revenue growth','Gross profit TTM','Gross margin','Operating income TTM','D&A TTM','EBITDA TTM','EBITDA margin',
  'Interest expense TTM','Lease cost TTM','Fixed charges TTM','EBITDA / fixed charges','Pretax income TTM','Income tax TTM','Net income TTM','Diluted EPS TTM',
  'Diluted shares (latest qtr)','Shares outstanding (cover)','CFO TTM','Capex TTM','FCF TTM','SBC TTM','Dividends TTM','Buybacks TTM','Acquisitions TTM',
  'Cash + ST investments','Total debt','Lease liabilities','Net cash (debt)','Total assets','Equity','Goodwill + intangibles',
  'ROA TTM','ROE TTM','Net interest income TTM','Provision TTM','Deposits','Loans','Updated'];

function ttm_(s) { // sum of last 4 consecutive quarters
  var q = (s || []).filter(function(r){ return r.p == 'Q'; });
  if (q.length < 4) return null;
  var last = q.slice(-4);
  var span = (Date.parse(last[3].end) - Date.parse(last[0].end)) / 864e5;
  if (span < 250 || span > 300) return null;
  return { v: last.reduce(function(a, r){ return a + r.val; }, 0), end: last[3].end, form: last[3].form, filed: last[3].filed, accn: last[3].accn };
}
function ttmAgo_(s) {
  var q = (s || []).filter(function(r){ return r.p == 'Q'; });
  if (q.length < 8) return null;
  var last = q.slice(-8, -4);
  return last.reduce(function(a, r){ return a + r.val; }, 0);
}
function inst_(s, back) { // latest instant, or the one ~a year earlier
  var i = (s || []).filter(function(r){ return r.p == 'I'; });
  if (!i.length) return null;
  var L = i[i.length - 1];
  if (!back) return L.val;
  var target = Date.parse(L.end) - 365 * 864e5, best = null;
  i.forEach(function(r){ var d = Math.abs(Date.parse(r.end) - target); if (d < 50 * 864e5 && (!best || d < best.d)) best = { d: d, v: r.val }; });
  return best ? best.v : null;
}
function latest_(S) {
  var T = function(k){ var x = ttm_(S[k]); return x ? x.v : null; };
  var I = function(k){ return inst_(S[k]); };
  var n = function(v){ return v == null ? 0 : v; };
  var any = function(){ for (var a = 0; a < arguments.length; a++) if (arguments[a] != null) return true; return false; };
  // Reference period = the newest TTM among revenue, net interest income and net income. A series that
  // stopped being reported (e.g. a filer switched revenue tags) is ignored if it ends more than ~5 months earlier.
  var cands = [ttm_(S['Revenue']), ttm_(S['Net interest income']), ttm_(S['Net income'])].filter(Boolean);
  var ref = cands.sort(function(a, b){ return a.end < b.end ? 1 : -1; })[0] || null;
  var fresh = function(x){ return x && ref && (new Date(ref.end) - new Date(x.end)) < 150 * 864e5 ? x : null; };
  var rev = fresh(ttm_(S['Revenue'])) || fresh(ttm_(S['Net interest income']));
  var revAgo = ttmAgo_(S['Revenue']);
  // Gross profit is no longer a Field Map item (Kevin, 19 Dec 2026): revenue less cost of revenue.
  var gp = T('Gross profit'); if (gp == null && T('Revenue') != null && T('Cost of revenue') != null) gp = T('Revenue') - T('Cost of revenue');
  var oi = T('Operating income'), da = T('D&A');
  var ebitda = oi != null && da != null ? oi + da : null;
  // Operating lease cost was dropped from the Field Map; the column stays (blank) so Latest keeps its layout.
  var intx = T('Interest expense'), lease = T('Operating lease cost');
  var fixed = any(intx, lease) ? n(intx) + n(lease) : null;
  var cfo = T('CFO'), capex = T('Capex');
  // Cash now includes short-term investments, and Short-term debt merges current debt and short-term
  // borrowings (Field Map, 19 Dec 2026). The old item names are still read if a Field Map has them.
  var cash = any(I('Cash'), I('Short-term investments')) ? n(I('Cash')) + n(I('Short-term investments')) : null;
  var debt = any(I('Short-term debt'), I('Debt, current'), I('Debt, noncurrent'), I('Short-term borrowings'))
    ? n(I('Short-term debt')) + n(I('Debt, current')) + n(I('Debt, noncurrent')) + n(I('Short-term borrowings')) : null;
  var assets = I('Total assets'), eq = I('Equity'), assets0 = inst_(S['Total assets'], true), eq0 = inst_(S['Equity'], true);
  var ni = T('Net income');
  var avgA = assets != null && assets0 != null ? (assets + assets0) / 2 : assets, avgE = eq != null && eq0 != null ? (eq + eq0) / 2 : eq;
  var revT = rev ? rev.v : null;
  var shs = (S['Diluted shares'] || []).slice(-1)[0];
  return [ref ? ref.end : '', ref ? ref.form : '', ref ? ref.filed : '', ref ? ref.accn : '',
    revT, revAgo, revT != null && revAgo ? revT / revAgo - 1 : null, gp, gp != null && revT ? gp / revT : null, oi, da, ebitda, ebitda != null && revT ? ebitda / revT : null,
    intx, lease, fixed, ebitda != null && fixed ? ebitda / fixed : null, T('Pretax income'), T('Income tax'), ni, T('Diluted EPS'),
    shs ? shs.val : null, I('Shares outstanding'), cfo, capex, cfo != null && capex != null ? cfo - capex : null, T('SBC'), T('Dividends paid'), T('Buybacks'), T('Acquisitions'),
    cash, debt, I('Lease liabilities'), cash != null || debt != null ? n(cash) - n(debt) : null, assets, eq,
    any(I('Goodwill'), I('Intangibles')) ? n(I('Goodwill')) + n(I('Intangibles')) : null,
    ni != null && avgA ? ni / avgA : null, ni != null && avgE ? ni / avgE : null,
    T('Net interest income'), T('Provision for credit losses'), I('Deposits'), I('Loans')];
}

module.exports = { buildCompany_, LATEST_HDR, DATA_HDR };

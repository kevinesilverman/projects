"""Madison data store loader -> BigQuery project madison-research-dept.

Run by .github/workflows/madison-data.yml (monthly on the 3rd, or by hand).
Signs in with the keyless GitHub -> Google link (service account madison-loader); no key file exists.
Public data only (SEC EDGAR, ETFdb ranking, public prices). No client data, nothing committed.

Steps (STEPS env, comma list; default all):
  rankings   top 100 US ETFs by AUM from ETFdb -> etf.rankings (one snapshot per month) + ref.funds
  holdings   latest N-PORT-P for every fund in ref.funds -> etf.filings, etf.holdings (append new filings only)
  companies  SEC ticker/CIK/exchange list + SIC for held companies -> ref.companies
  financials SEC XBRL frames (key line items, recent quarters/years) -> sec.facts (adds and updates; never drops a quarter)
  prices     daily closes for held tickers + funds -> market.prices (append new days)
  views      (re)create views.* SQL views
  extract    write fund summary + top holdings into the Madison ETF Dashboard (BQ_ tabs)
"""
import csv, datetime as dt, gzip, io, json, os, re, sys, time, urllib.request, urllib.error
from concurrent.futures import ThreadPoolExecutor

from google.cloud import bigquery

PROJECT = "madison-research-dept"
UA = "Madison Partners LC research kevin.e.silverman@gmail.com"
STEPS = [s.strip() for s in (os.environ.get("STEPS") or "rankings,holdings,companies,financials,prices,views,extract").split(",") if s.strip()]
ONLY_FUNDS = [s.strip().upper() for s in (os.environ.get("FUNDS") or "").split(",") if s.strip()]
DASHBOARD_ID = "1UUHVJ1hF6zH76LMcHi4H5oopfWK0uFr8BwONt-tpwn4"
HERE = os.path.dirname(os.path.abspath(__file__))
NOW = dt.datetime.now(dt.timezone.utc)
TODAY = NOW.date().isoformat()

bq = bigquery.Client(project=PROJECT)
log_lines = []


def log(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    log_lines.append(s)


# ---------------------------------------------------------------- http
_last = [0.0]


def get(url, kind="text", sec=True, tries=3, timeout=90):
    for a in range(tries):
        if sec:  # SEC fair-access: stay under 10 requests/second
            wait = 0.12 - (time.time() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA if sec else "Mozilla/5.0 (Madison research)", "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                b = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                t = b.decode("utf-8", "replace")
                return json.loads(t) if kind == "json" else t
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            log("  http", e.code, url.split("?")[0][-80:])
        except Exception as e:  # network
            log("  network", type(e).__name__, url.split("?")[0][-80:])
        time.sleep(2 * (a + 1))
    return None


# ---------------------------------------------------------------- bigquery helpers
def table(ds, name):
    return f"{PROJECT}.{ds}.{name}"


def load_rows(ds, name, schema, rows, mode="append"):
    if not rows and mode == "append":
        return 0
    cfg = bigquery.LoadJobConfig(
        schema=[bigquery.SchemaField(n, t) for n, t in schema],
        source_format=bigquery.SourceFormat.NEWLINE_DELIMITED_JSON,
        write_disposition=bigquery.WriteDisposition.WRITE_APPEND if mode == "append" else bigquery.WriteDisposition.WRITE_TRUNCATE,
        create_disposition=bigquery.CreateDisposition.CREATE_IF_NEEDED,
    )
    data = "\n".join(json.dumps(r, default=str) for r in rows).encode()
    bq.load_table_from_file(io.BytesIO(data), table(ds, name), job_config=cfg).result()
    return len(rows)


def query(sql):
    return list(bq.query(sql).result())


def exists(ds, name):
    try:
        bq.get_table(table(ds, name))
        return True
    except Exception:
        return False


def num(v):
    try:
        return float(v)
    except Exception:
        return None


# ---------------------------------------------------------------- rankings
def step_rankings():
    seed = list(csv.DictReader(open(os.path.join(HERE, "funds_seed.csv"))))
    top = []
    html = get("https://etfdb.com/compare/market-cap/", sec=False)
    if html:
        # rows: <td data-th="Symbol"><a ...>VOO</a></td> <td data-th="Name">..</td> <td data-th="AUM">$1,011,400,000.00</td>
        for m in re.finditer(r'data-th="Symbol"[^>]*>(?:<a[^>]*>)?\s*([A-Z.\-]+)\s*(?:</a>)?</td>\s*<td[^>]*data-th="Name"[^>]*>(?:<a[^>]*>)?\s*([^<]+?)\s*(?:</a>)?</td>\s*<td[^>]*data-th="AUM"[^>]*>\s*\$([\d,.]+)', html):
            top.append((m.group(1), m.group(2).strip(), float(m.group(3).replace(",", "")) * 1000))
    source = "ETFdb etfdb.com/compare/market-cap"
    if len(top) < 90:
        log("rankings: ETFdb list not readable this run (", len(top), "rows ); keeping the seed list from Dec 21, 2026")
        top = [(r["ticker"], "", None) for r in sorted([r for r in seed if r["top100_rank"]], key=lambda r: int(r["top100_rank"]))]
        source = "seed list (ETFdb, read Dec 21, 2026)"
    top = top[:100]
    month = TODAY[:7] + "-01"
    if exists("etf", "rankings"):
        bq.query(f"DELETE FROM `{table('etf','rankings')}` WHERE as_of_month = DATE '{month}'").result()
    load_rows("etf", "rankings", [("as_of_month", "DATE"), ("rank", "INT64"), ("ticker", "STRING"), ("name", "STRING"), ("aum_usd", "FLOAT64"), ("source", "STRING"), ("loaded_at", "TIMESTAMP")],
              [{"as_of_month": month, "rank": i + 1, "ticker": t, "name": n, "aum_usd": a, "source": source, "loaded_at": NOW.isoformat()} for i, (t, n, a) in enumerate(top)])
    # funds = Category 1 (Vanguard set, fixed) + this month's top 100
    cls = {r["ticker"]: r for r in seed}
    rank = {t: i + 1 for i, (t, _, _) in enumerate(top)}
    funds = []
    for r in seed:
        if r["category"] == "1":
            funds.append({"ticker": r["ticker"], "category": "1", "grp": r["grp"], "asset_class": r["asset_class"], "top100_rank": rank.get(r["ticker"]), "in_category1": True})
    for t, n, a in top:
        if any(f["ticker"] == t for f in funds):
            continue
        c = cls.get(t, {})
        funds.append({"ticker": t, "category": "2", "grp": "Top 100", "asset_class": c.get("asset_class") or "Unclassified", "top100_rank": rank[t], "in_category1": False})
    load_rows("ref", "funds", [("ticker", "STRING"), ("category", "STRING"), ("grp", "STRING"), ("asset_class", "STRING"), ("top100_rank", "INT64"), ("in_category1", "BOOL")], funds, mode="truncate")
    log("rankings:", len(top), "ranked from", source, "| funds tracked:", len(funds))


# ---------------------------------------------------------------- holdings
def tag(s, t):
    m = re.search("<" + t + r"[^>]*>([\s\S]*?)</" + t + ">", s)
    return m.group(1).strip() if m else ""


def attr(s, t):
    m = re.search("<" + t + r'\s+value="([^"]*)"', s)
    return m.group(1).strip() if m else ""


def step_holdings():
    funds = [r.ticker for r in query(f"SELECT ticker FROM `{table('ref','funds')}` ORDER BY category, ticker")]
    if ONLY_FUNDS:
        funds = [f for f in funds if f in ONLY_FUNDS] or ONLY_FUNDS
    mf = get("https://www.sec.gov/files/company_tickers_mf.json", "json")
    if not mf:
        raise SystemExit("SEC fund ticker file unavailable")
    fmap = {str(r[3]).upper(): (r[0], r[1]) for r in mf["data"]}
    have = set()
    if exists("etf", "filings"):
        have = {r.accession for r in query(f"SELECT DISTINCT accession FROM `{table('etf','filings')}` WHERE accession IS NOT NULL")}
    subs, hdrs = {}, {}
    frows, hrows = [], []
    for f in funds:
        if f not in fmap:
            log(f, "- no SEC fund series (not an N-PORT filer: e.g. unit trust or commodity/crypto trust)")
            frows.append({"fund": f, "status": "no N-PORT (not a registered fund series)", "loaded_at": NOW.isoformat()})
            continue
        cik, series = fmap[f]
        if cik not in subs:
            subs[cik] = get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", "json")
        rec = (subs[cik] or {}).get("filings", {}).get("recent", {})
        acc = None
        for i, form in enumerate(rec.get("form", [])):
            if form != "NPORT-P":
                continue
            a = rec["accessionNumber"][i]
            if a not in hdrs:
                h = get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{a.replace('-', '')}/{a}.hdr.sgml")
                hdrs[a] = re.findall(r"<SERIES-ID>\s*(S\d+)", h or "")
            if series in hdrs[a]:
                acc = a
                break
        if not acc:
            log(f, "- no N-PORT-P found in recent filings")
            frows.append({"fund": f, "cik": str(cik), "series_id": series, "status": "no recent N-PORT-P", "loaded_at": NOW.isoformat()})
            continue
        if acc in have:
            log(f, "- latest filing", acc, "already loaded")
            continue
        xml = get(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/primary_doc.xml", timeout=300)
        if not xml:
            log(f, "- N-PORT document not readable", acc)
            continue
        as_of = tag(xml, "repPdDate") or tag(xml, "repPdEnd")
        blocks = [b.split("</invstOrSec>")[0] for b in xml.split("<invstOrSec>")[1:]]
        for b in blocks:
            t = (attr(b, "ticker") or "").upper()
            hrows.append({
                "fund": f, "accession": acc, "report_date": as_of or None,
                "name": tag(b, "name"), "title": tag(b, "title"), "ticker": t or None,
                "cusip": tag(b, "cusip") or None, "isin": attr(b, "isin") or None, "lei": tag(b, "lei") or None,
                "asset_cat": tag(b, "assetCat") or None, "issuer_cat": tag(b, "issuerCat") or None,
                "country": tag(b, "invCountry") or None, "balance": num(tag(b, "balance")), "units": tag(b, "units") or None,
                "value_usd": num(tag(b, "valUSD")), "pct_val": num(tag(b, "pctVal")), "loaded_at": NOW.isoformat(),
            })
        frows.append({"fund": f, "cik": str(cik), "series_id": series, "accession": acc, "report_date": as_of or None,
                      "net_assets": num(tag(xml, "netAssets")), "n_holdings": len(blocks), "status": "loaded", "loaded_at": NOW.isoformat()})
        log(f, "as of", as_of, "holdings:", len(blocks))
        if len(hrows) > 150000:  # flush big batches
            load_rows("etf", "holdings", HOLD_SCHEMA, hrows)
            hrows = []
    load_rows("etf", "holdings", HOLD_SCHEMA, hrows)
    load_rows("etf", "filings", [("fund", "STRING"), ("cik", "STRING"), ("series_id", "STRING"), ("accession", "STRING"), ("report_date", "DATE"),
                                 ("net_assets", "FLOAT64"), ("n_holdings", "INT64"), ("status", "STRING"), ("loaded_at", "TIMESTAMP")], frows)
    log("holdings: filings logged", len(frows))


HOLD_SCHEMA = [("fund", "STRING"), ("accession", "STRING"), ("report_date", "DATE"), ("name", "STRING"), ("title", "STRING"), ("ticker", "STRING"),
               ("cusip", "STRING"), ("isin", "STRING"), ("lei", "STRING"), ("asset_cat", "STRING"), ("issuer_cat", "STRING"), ("country", "STRING"),
               ("balance", "FLOAT64"), ("units", "STRING"), ("value_usd", "FLOAT64"), ("pct_val", "FLOAT64"), ("loaded_at", "TIMESTAMP")]


# ---------------------------------------------------------------- companies
def norm(s):
    s = " " + re.sub(r"[^A-Z0-9& ]", " ", str(s).upper().replace("&AMP;", "&"))
    s = re.sub(r"\b(INCORPORATED|INC|CORPORATION|CORP|COMPANY|CO|LTD|LIMITED|PLC|HOLDINGS?|GROUP|THE|CLASS [A-Z]|CL [A-Z]|NV|SA|AG|LP|LLC|REIT|TRUST|NEW|DEL)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def step_companies():
    ex = get("https://www.sec.gov/files/company_tickers_exchange.json", "json")
    if not ex:
        raise SystemExit("SEC company ticker file unavailable")
    cols = ex["fields"]
    rows = [dict(zip(cols, r)) for r in ex["data"]]
    # every equity line the funds hold -> CIK, by ticker first, then by company name
    held = query(f"""SELECT DISTINCT UPPER(ticker) t, name FROM `{table('etf','holdings')}` WHERE asset_cat='EC'""")
    by_t, by_n = {}, {}
    for r in rows:
        t = str(r["ticker"]).upper()
        by_t.setdefault(t, r)
        by_t.setdefault(t.replace("-", "."), r)
        by_n.setdefault(norm(r["name"]), r)
    smap, ciks, seen = [], {}, set()
    for h in held:
        key = ("t", h.t) if h.t else ("n", h.name)
        if key in seen:
            continue
        r, how = None, None
        if h.t:
            r = by_t.get(h.t) or by_t.get(h.t.replace(".", "-")) or by_t.get(h.t.replace("/", "-"))
            how = "ticker"
        if not r and h.name:
            r = by_n.get(norm(h.name))
            how = "name"
        if r:
            ciks[r["cik"]] = r
            seen.add(key)
            smap.append({"holding_ticker": h.t or None, "holding_name": None if h.t else h.name, "cik": str(r["cik"]), "ticker": str(r["ticker"]).upper(), "match": how})
    load_rows("ref", "security_map", [("holding_ticker", "STRING"), ("holding_name", "STRING"), ("cik", "STRING"), ("ticker", "STRING"), ("match", "STRING")], smap, mode="truncate")
    log("companies: held equity lines matched to an SEC company:", len(smap), "of", len(held), "| unique companies:", len(ciks))

    def sic(cik):
        s = get(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json", "json") or {}
        return cik, s.get("sic"), s.get("sicDescription"), s.get("stateOfIncorporation"), s.get("fiscalYearEnd")
    info = {}
    for i, cik in enumerate(ciks):  # sequential: SEC limit of 10 req/s
        c, a, b, st, fye = sic(cik)
        info[c] = (a, b, st, fye)
        if i % 500 == 0:
            log("  sic", i, "/", len(ciks))
    out = []
    for cik, r in ciks.items():
        a, b, st, fye = info.get(cik, (None, None, None, None))
        out.append({"cik": str(cik), "ticker": str(r["ticker"]).upper(), "name": r["name"], "exchange": r.get("exchange"),
                    "sic": a, "sic_description": b, "is_bank": bool(a) and str(a) in ("6021", "6022", "6029", "6035", "6036", "6111", "6712"),
                    "fiscal_year_end": fye, "loaded_at": NOW.isoformat()})
    load_rows("ref", "companies", [("cik", "STRING"), ("ticker", "STRING"), ("name", "STRING"), ("exchange", "STRING"), ("sic", "STRING"),
                                   ("sic_description", "STRING"), ("is_bank", "BOOL"), ("fiscal_year_end", "STRING"), ("loaded_at", "TIMESTAMP")], out, mode="truncate")
    log("companies: ref.companies rows", len(out))


# ---------------------------------------------------------------- financials (SEC XBRL frames)
DURATION = ["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax", "SalesRevenueNet", "RevenuesNetOfInterestExpense",
            "NetIncomeLoss", "OperatingIncomeLoss", "DepreciationDepletionAndAmortization", "DepreciationAndAmortization", "DepreciationAmortizationAndAccretionNet",
            "NetCashProvidedByUsedInOperatingActivities", "PaymentsToAcquirePropertyPlantAndEquipment",
            "PaymentsOfDividends", "PaymentsOfDividendsCommonStock", "InterestIncomeExpenseNet", "ProvisionForLoanLeaseAndOtherLosses", "ProvisionForCreditLosses"]
INSTANT = ["Assets", "StockholdersEquity", "StockholdersEquityIncludingPortionAttributableToNoncontrollingInterest", "CashAndCashEquivalentsAtCarryingValue",
           "ShortTermInvestments", "LongTermDebt", "LongTermDebtNoncurrent", "LongTermDebtCurrent", "DebtCurrent", "ShortTermBorrowings",
           "Deposits", "LoansAndLeasesReceivableNetReportedAmount", "CommonStockSharesOutstanding"]


def periods():
    y, q = NOW.year, (NOW.month - 1) // 3  # q = last completed quarter (0 means Q4 of last year)
    if q == 0:
        y, q = y - 1, 4
    quarters = []
    yy, qq = y, q
    for _ in range(10):
        quarters.append((yy, qq))
        qq -= 1
        if qq == 0:
            yy, qq = yy - 1, 4
    years = [y - 1, y - 2, y - 3] if q < 4 else [y, y - 1, y - 2]
    return quarters, years


def step_financials():
    quarters, years = periods()
    jobs = []
    for t in DURATION:
        for yy, qq in quarters:
            jobs.append(("us-gaap", t, "USD", f"CY{yy}Q{qq}", "Q"))
        for yy in years:
            jobs.append(("us-gaap", t, "USD", f"CY{yy}", "FY"))
    for t in INSTANT:
        unit = "shares" if t == "CommonStockSharesOutstanding" else "USD"
        for yy, qq in quarters[:6]:
            jobs.append(("us-gaap", t, unit, f"CY{yy}Q{qq}I", "I"))
    for yy, qq in quarters[:6]:
        jobs.append(("dei", "EntityCommonStockSharesOutstanding", "shares", f"CY{yy}Q{qq}I", "I"))
    rows = []
    for i, (tax, t, unit, frame, kind) in enumerate(jobs):
        d = get(f"https://data.sec.gov/api/xbrl/frames/{tax}/{t}/{unit}/{frame}.json", "json")
        if not d:
            continue
        for r in d.get("data", []):
            rows.append({"taxonomy": tax, "tag": t, "unit": unit, "frame": frame, "kind": kind, "cik": str(r.get("cik")),
                         "entity": r.get("entityName"), "start": r.get("start"), "end": r.get("end"), "val": r.get("val"),
                         "accn": r.get("accn"), "loaded_at": NOW.isoformat()})
        if i % 50 == 0:
            log("  frames", i, "/", len(jobs), "rows so far", len(rows))
    save_facts(rows)
    log("financials: fetched", len(rows), "rows from", len(jobs), "frames")


FACT_SCHEMA = [("taxonomy", "STRING"), ("tag", "STRING"), ("unit", "STRING"), ("frame", "STRING"), ("kind", "STRING"), ("cik", "STRING"),
               ("entity", "STRING"), ("start", "DATE"), ("end", "DATE"), ("val", "FLOAT64"), ("accn", "STRING"), ("loaded_at", "TIMESTAMP")]
FACT_KEY = ("taxonomy", "tag", "unit", "frame", "cik")


def facts_merge_sql(target, stage):
    """Add new facts and update changed ones. Rows already in the target are never deleted, so
    quarters that fall out of the fetch window (for example 2024 Q2, FY2023) stay."""
    q = lambda c: f"`{c}`"  # "end" is a reserved word in BigQuery
    on = " AND ".join(f"t.{q(k)} = s.{q(k)}" for k in FACT_KEY)
    cols = [n for n, _ in FACT_SCHEMA]
    upd = ", ".join(f"{q(c)} = s.{q(c)}" for c in cols if c not in FACT_KEY)
    return (f"MERGE `{target}` t USING (SELECT * FROM `{stage}` "
            f"QUALIFY ROW_NUMBER() OVER (PARTITION BY {', '.join(q(k) for k in FACT_KEY)} ORDER BY loaded_at DESC) = 1) s ON {on} "
            f"WHEN MATCHED THEN UPDATE SET {upd} "
            f"WHEN NOT MATCHED THEN INSERT ({', '.join(q(c) for c in cols)}) VALUES ({', '.join('s.' + q(c) for c in cols)})")


def save_facts(rows):
    if not rows:
        log("financials: nothing fetched; sec.facts left as it is")
        return
    target = table("sec", "facts")
    if exists("sec", "facts"):
        # A same-day copy before any write, so one run can always be undone.
        backup = table("sec", "facts_backup_" + NOW.strftime("%Y%m%d"))
        bq.query(f"CREATE TABLE IF NOT EXISTS `{backup}` COPY `{target}`").result()
        log("financials: backup", backup.split(".")[-1])
    else:  # first ever run: nothing to keep
        load_rows("sec", "facts", FACT_SCHEMA, rows, mode="truncate")
        log("financials: sec.facts created with", len(rows), "rows")
        return
    load_rows("sec", "facts_stage", FACT_SCHEMA, rows, mode="truncate")  # the stage table only
    before = query(f"SELECT COUNT(*) n FROM `{target}`")[0]["n"]
    bq.query(facts_merge_sql(target, table("sec", "facts_stage"))).result()
    after = query(f"SELECT COUNT(*) n FROM `{target}`")[0]["n"]
    log("financials: sec.facts rows", before, "->", after)


# ---------------------------------------------------------------- prices
def yahoo(sym, start):
    p1 = int(dt.datetime.fromisoformat(start).replace(tzinfo=dt.timezone.utc).timestamp())
    d = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}?period1={p1}&period2={int(time.time())}&interval=1d&events=split",
            "json", sec=False, tries=2, timeout=30)
    try:
        r = d["chart"]["result"][0]
        ts, q = r["timestamp"], r["indicators"]["quote"][0]
        adj = (r["indicators"].get("adjclose") or [{}])[0].get("adjclose") or [None] * len(ts)
        return [(dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(), c, a, v) for t, c, a, v in zip(ts, q["close"], adj, q["volume"]) if c is not None]
    except Exception:
        return None


def step_prices():
    syms = [r.t for r in query(f"""
      SELECT DISTINCT ticker t FROM `{table('ref','companies')}`
      UNION DISTINCT SELECT ticker FROM `{table('ref','funds')}`""")]
    last = {}
    if exists("market", "prices"):
        last = {r.ticker: r.d.isoformat() for r in query(f"SELECT ticker, MAX(date) d FROM `{table('market','prices')}` GROUP BY ticker")}
    first = (NOW.date() - dt.timedelta(days=400)).isoformat()

    def one(s):
        start = last.get(s, first)
        return s, start, yahoo(s.replace(".", "-"), start)
    rows, miss = [], []
    with ThreadPoolExecutor(6) as ex:
        for s, start, bars in ex.map(one, syms):
            if bars is None:
                miss.append(s)
                continue
            for d_, c, a, v in bars:
                if d_ > start or s not in last:
                    rows.append({"ticker": s, "date": d_, "close": c, "adj_close": a, "volume": v, "source": "Yahoo Finance", "loaded_at": NOW.isoformat()})
    load_rows("market", "prices", [("ticker", "STRING"), ("date", "DATE"), ("close", "FLOAT64"), ("adj_close", "FLOAT64"), ("volume", "FLOAT64"),
                                   ("source", "STRING"), ("loaded_at", "TIMESTAMP")], rows)
    log("prices: rows added", len(rows), "| tickers", len(syms), "| no price found", len(miss), (" e.g. " + " ".join(miss[:15])) if miss else "")


# ---------------------------------------------------------------- views
def step_views():
    sql = open(os.path.join(HERE, "views.sql")).read().replace("{P}", PROJECT)
    for stmt in [s.strip() for s in sql.split(";\n") if s.strip()]:
        bq.query(stmt).result()
    log("views: created")


# ---------------------------------------------------------------- extract to the dashboard sheet
def step_extract():
    import google.auth
    from googleapiclient.discovery import build
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
    sh = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets()

    def put(tab, header, rows):
        meta = sh.get(spreadsheetId=DASHBOARD_ID, fields="sheets.properties.title").execute()
        if tab not in [s["properties"]["title"] for s in meta["sheets"]]:
            sh.batchUpdate(spreadsheetId=DASHBOARD_ID, body={"requests": [{"addSheet": {"properties": {"title": tab}}}]}).execute()
        sh.values().clear(spreadsheetId=DASHBOARD_ID, range=f"'{tab}'!A:ZZ").execute()
        vals = [header] + [[("" if v is None else (v.isoformat() if hasattr(v, "isoformat") else v)) for v in r] for r in rows]
        sh.values().update(spreadsheetId=DASHBOARD_ID, range=f"'{tab}'!A1", valueInputOption="RAW", body={"values": vals}).execute()

    fs = query(f"SELECT * FROM `{table('views','fund_summary')}` ORDER BY ticker")
    hdr = list(fs[0].keys()) if fs else ["ticker"]
    put("BQ_Fund_Summary", hdr, [list(r.values()) for r in fs])
    th = query(f"SELECT fund, rnk, ticker, name, weight_pct, has_sec_data FROM `{table('views','fund_top_holdings')}` WHERE rnk <= 25 ORDER BY fund, rnk")
    put("BQ_Top_Holdings", ["fund", "rank", "ticker", "name", "weight_pct", "has_sec_data"], [list(r.values()) for r in th])
    put("BQ_Status", ["item", "value"], [["Last run (UTC)", NOW.strftime("%Y-%m-%d %H:%M")], ["Source", "BigQuery madison-research-dept (views.fund_summary, views.fund_top_holdings)"]]
        + [["log", l] for l in log_lines[-40:]])
    log("extract: wrote", len(fs), "funds and", len(th), "top-holding rows to the dashboard")


if __name__ == "__main__":
    for s in STEPS:
        t0 = time.time()
        log("== step", s)
        globals()["step_" + s]()
        log("== done", s, f"{time.time() - t0:.0f}s")

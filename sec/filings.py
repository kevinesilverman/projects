"""SEC filings log: finds new filings for Madison's watched names and appends them to a Google Sheet.

Run by .github/workflows/sec-filings.yml. Uses the SEC submissions API (data.sec.gov), no login or key.
Watched names = Universe tab of the Madison SEC Master Data sheet, Active = Y, every list except "Screen".

Sheet tabs written:
  Filings  append-only. One row per filing, stamped with when we first saw it. Never edited or cleared.
  Checks   append-only. One row per run, including runs that find nothing.
  Names    current status, one row per name (rewritten each run).

This repo is public: print counts only, never tickers. No data is stored here.
"""
import datetime as dt, json, os, sys, time, urllib.error, urllib.request
from zoneinfo import ZoneInfo

UA = "Madison Partners LC research kevin.e.silverman@gmail.com"   # SEC asks callers to identify themselves
CT = ZoneInfo("America/Chicago")
SINCE = os.environ.get("SINCE") or "2026-12-01"                   # earliest filing date ever logged
OVERLAP = 10                                                      # days re-checked for late-posted filings
FILINGS_HDR = ["First seen (CT)", "Ticker", "List", "Form", "8-K items", "Filed", "Accepted by SEC (UTC)",
               "Period", "Priority", "What it is", "Link", "Accession"]
CHECKS_HDR = ["Checked at (CT)", "Names checked", "Errors", "New filings", "High priority", "Note"]
NAMES_HDR = ["Ticker", "List", "CIK", "Last checked OK (CT)", "Newest filing", "Form", "Status"]

ITEMS = {"1.01": "Material agreement", "1.02": "Agreement ended", "1.03": "Bankruptcy", "1.05": "Cyber incident",
         "2.01": "Acquisition or sale completed", "2.02": "Earnings results", "2.03": "New debt", "2.04": "Debt triggered",
         "2.05": "Restructuring costs", "2.06": "Impairment", "3.01": "Listing notice", "3.02": "Unregistered share sale",
         "3.03": "Holder rights changed", "4.01": "Auditor change", "4.02": "Past financials unreliable",
         "5.01": "Change of control", "5.02": "Director or officer change", "5.03": "Bylaws or fiscal year change",
         "5.07": "Shareholder vote", "7.01": "Investor disclosure", "8.01": "Other event", "9.01": "Exhibits"}
HIGH_ITEMS = {"1.01", "1.02", "1.03", "1.05", "2.01", "2.02", "2.03", "2.04", "2.05", "2.06", "3.01", "4.01", "4.02", "5.01", "5.02"}
HIGH_FORMS = ("10-K", "10-Q", "20-F", "40-F", "6-K", "10-KT", "NT 10", "425", "S-4", "F-4", "DEFM14A", "PREM14A",
              "SC TO", "SC 14D9", "SC 13E3", "SC 13D", "SCHEDULE 13D")
LOW_FORMS = ("3", "4", "5", "144", "SC 13G", "SCHEDULE 13G", "UPLOAD", "CORRESP", "ARS")


def base(form):
    return form[:-2] if form.endswith("/A") else form


def classify(form, items):
    """(priority, plain description)"""
    codes = [i.strip() for i in (items or "").split(",") if i.strip()]
    b = base(form)
    if b == "8-K":
        words = "; ".join(ITEMS.get(c, "Item " + c) for c in codes if c != "9.01") or "Current report"
        return ("High" if HIGH_ITEMS & set(codes) else "Medium"), words
    if b in LOW_FORMS or b.startswith(("SC 13G", "SCHEDULE 13G")):
        return "Low", {"3": "Insider: first report", "4": "Insider trade", "5": "Insider: annual",
                       "144": "Insider plans to sell"}.get(b, "Routine")
    if b.startswith(HIGH_FORMS):
        names = {"10-K": "Annual report", "10-Q": "Quarterly report", "20-F": "Annual report (foreign)",
                 "6-K": "Current report (foreign)"}
        return "High", names.get(b, "Deal, control or late-filing document")
    return "Medium", "Other filing"


def parse(sub, since):
    """Filings on or after `since` from one submissions reply, oldest first."""
    r = sub.get("filings", {}).get("recent", {})
    out = []
    for i, acc in enumerate(r.get("accessionNumber", [])):
        if r["filingDate"][i] < since:
            continue
        form, items = r["form"][i], r.get("items", [""] * (i + 1))[i]
        pr, what = classify(form, items)
        cik = str(int(sub["cik"]))
        doc = r.get("primaryDocument", [""] * (i + 1))[i]
        link = f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc or acc + '-index.htm'}"
        out.append({"form": form, "items": items, "filed": r["filingDate"][i], "accepted": r["acceptanceDateTime"][i],
                    "period": r.get("reportDate", [""] * (i + 1))[i], "priority": pr, "what": what, "link": link, "acc": acc})
    return sorted(out, key=lambda f: f["accepted"])


def sec_get(url):
    err = ""
    for a in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=45) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            err = f"SEC answered {e.code}"
            if e.code == 404:
                break
        except Exception as e:
            err = type(e).__name__
        time.sleep(3 * (a + 1))
    raise RuntimeError(err)


def run(watch, seen, now, fetch=sec_get, pause=0.2, prior=None):
    """watch: [(ticker, list, cik)]. seen: set of (ticker, accession). Returns filings rows, names rows, check row."""
    stamp = now.strftime("%Y-%m-%d %H:%M")
    # Before a name has any row, look back to SINCE; after that, OVERLAP days is enough unless checks lapsed.
    prior = prior or {}
    new, names, errors, high = [], [], 0, 0
    for t, lst, cik in watch:
        last_ok = prior.get(t, "")
        since = SINCE
        if last_ok:
            since = max(SINCE, (dt.date.fromisoformat(last_ok[:10]) - dt.timedelta(days=OVERLAP)).isoformat())
        try:
            if not str(cik).strip():
                raise RuntimeError("no CIK")
            sub = fetch(f"https://data.sec.gov/submissions/CIK{int(cik):010d}.json")
            for f in parse(sub, since):
                if (t, f["acc"]) in seen:
                    continue
                seen.add((t, f["acc"]))
                high += f["priority"] == "High"
                new.append([stamp, t, lst, f["form"], f["items"], f["filed"], f["accepted"], f["period"],
                            f["priority"], f["what"], f["link"], f["acc"]])
            rec = sub.get("filings", {}).get("recent", {})
            names.append([t, lst, str(cik), stamp, (rec.get("filingDate") or [""])[0], (rec.get("form") or [""])[0], "OK"])
        except Exception as e:
            errors += 1
            names.append([t, lst, str(cik), last_ok, "", "", f"ERROR {stamp}: {str(e)[:80]}"])
        time.sleep(pause)
    new.sort(key=lambda r: r[6])
    note = "all names checked" if not errors else f"{errors} not checked; see Names tab"
    return new, names, [stamp, len(watch) - errors, errors, len(new), high, note]


def main():
    import google.auth
    from googleapiclient.discovery import build
    log_id, master_id = os.environ["FILINGS_SHEET"], os.environ["MASTER_SHEET"]
    creds, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/spreadsheets"])
    v = build("sheets", "v4", credentials=creds, cache_discovery=False).spreadsheets().values()
    get = lambda sid, rng: v.get(spreadsheetId=sid, range=rng).execute(num_retries=4).get("values", [])
    add = lambda rng, rows: v.append(spreadsheetId=log_id, range=rng, valueInputOption="RAW",
                                     insertDataOption="INSERT_ROWS", body={"values": rows}).execute(num_retries=2)

    watch = []
    for r in get(master_id, "Universe!A2:D"):
        r += [""] * (4 - len(r))
        if r[0].strip() and r[3].strip().upper() == "Y" and r[1].strip().lower() != "screen":
            watch.append((r[0].strip().upper(), r[1].strip(), r[2].strip()))
    if not watch:
        sys.exit("no watched names found")
    if get(log_id, "Filings!A1:L1") != [FILINGS_HDR]:
        sys.exit("Filings header is not as expected; nothing written")
    seen = {(r[1], r[11]) for r in get(log_id, "Filings!A2:L") if len(r) > 11}
    prior = {r[0]: r[3] for r in get(log_id, "Names!A2:D") if len(r) > 3 and r[3]}

    new, names, check = run(watch, seen, dt.datetime.now(CT), prior=prior)
    if new:
        add("Filings!A1", new)          # filings first: if this fails, Names keeps the old check time and we retry
    v.clear(spreadsheetId=log_id, range="Names!A2:G").execute(num_retries=4)
    v.update(spreadsheetId=log_id, range="Names!A1", valueInputOption="RAW", body={"values": [NAMES_HDR] + names}).execute(num_retries=4)
    add("Checks!A1", [check])
    print(f"names checked {check[1]}, errors {check[2]}, new filings {check[3]}, high priority {check[4]}")
    if check[2] > len(watch) / 2:
        sys.exit("more than half the names failed")


if __name__ == "__main__":
    main()

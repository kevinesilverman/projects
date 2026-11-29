"""Privacy gate for Madison apps. A page that fails is never published.

Checks (on visible text and script string data; data: URIs removed):
  - account numbers: 8+ digit runs, masked numbers (xxxx1234, ****1234,
    "ending in 1234"), or "acct"/"account" followed by a number
  - dollar balances: $1,000 or more written out (not checked on apps named
    "... Trade report", which must show expected dollar values per account) (share prices such as
    $45.20 and company figures such as "$412 million" are allowed)
  - client names: any name in the BLOCKED_NAMES list (GitHub secret only,
    one per line or comma-separated; never committed)

Usage: python scripts/privacy.py <file.html> [...]   -> exit 1 on any hit
"""
import html
import os
import re
import sys

RULES = [
    ("account number", re.compile(r"(?<![\d.])\d{8,}(?![\d.])")),
    ("account number", re.compile(r"(?i)(?:x{2,}|\*{2,}|#{2,}|•{2,})[-\s]?\d{3,6}\b")),
    ("account number", re.compile(r"(?i)\bending\s+in\s+\d{3,}")),
    ("account number", re.compile(r"(?i)\b(?:acct|account)\s*(?:no\.?|number|num|#)?\s*[:#]?\s*[A-Z]{0,3}[-\s]?\d{3,}")),
    # $1,000+ written out (an account-sized amount). Company figures stated in
    # millions or billions ("$412 million revenue", "$1,250M") are allowed.
    ("dollar balance", re.compile(r"(?i)\$\s?(?:\d{1,3}(?:,\d{3})+|\d{4,})(?:\.\d+)?(?!\.?\d)(?!\s?(?:mm|m|bn|b|million|billion|trillion)\b)")),
]


def visible_text(page):
    """Text a reader could see, plus string data inside <script> blocks
    (pages that render from embedded JSON are checked too)."""
    scripts = re.findall(r"(?is)<script\b[^>]*>(.*?)</script>", page)
    strings = " ".join(m for s in scripts for m in re.findall(r'"((?:[^"\\\n]|\\.){0,400})"', s))
    t = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page) + " " + strings
    t = re.sub(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=\s]+", " ", t)
    t = re.sub(r"(?s)<!--.*?-->", " ", t)
    t = re.sub(r"<[^>]+>", " ", t)
    t = html.unescape(t)
    return re.sub(r"\s+", " ", t)


# Kevin, Nov 28 2026: trade reports must show expected dollar values per account
# (the trade hasn't happened yet; post-trade they show the biggest trading gaps).
# Any app whose title contains "trade report" may show dollar amounts. Account
# numbers and client names are still blocked on every page.
DOLLARS_ALLOWED = re.compile(r"(?i)trade\s+report")


def dollars_allowed(title):
    return bool(title and DOLLARS_ALLOWED.search(title))


def blocked_names():
    raw = os.environ.get("BLOCKED_NAMES", "")
    return [n.strip() for n in re.split(r"[\n,;]", raw) if len(n.strip()) >= 3]


def check(page, title=""):
    """Return a list of (rule, hint) hits. Hints never echo the matched value."""
    text = visible_text(page)
    hits = []
    skip_dollars = dollars_allowed(title)
    for name, rx in RULES:
        if skip_dollars and name == "dollar balance":
            continue
        n = len(rx.findall(text))
        if n:
            hits.append((name, f"{n} match(es)"))
    for nm in blocked_names():
        if re.search(r"(?i)(?<!\w)" + re.escape(nm) + r"(?!\w)", text):
            hits.append(("client name", "a name on the blocked list"))
    return hits


if __name__ == "__main__":
    bad = 0
    for p in sys.argv[1:]:
        with open(p, encoding="utf-8", errors="replace") as f:
            h = check(f.read(), os.path.basename(p).rsplit(".", 1)[0])
        status = "PASS" if not h else "FAIL: " + "; ".join(f"{a} ({b})" for a, b in h)
        print(f"{os.path.basename(p)}: {status}")
        bad += bool(h)
    sys.exit(1 if bad else 0)

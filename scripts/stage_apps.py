"""Publisher step: turn the downloaded Madison Apps .html files into sealed files.

Usage: python scripts/stage_apps.py <download_dir> <drive_meta.json>
  drive_meta.json = [{"name": "PM Dashboard.html", "id": "<drive id>",
                      "modifiedTime": "2026-11-30T12:58:10Z"}, ...]
  (one entry per .html file now in the Drive folder; the html itself is
   <download_dir>/<name>)

What it does:
  - privacy pre-check on each page (account numbers; dollar amounts are never checked); a page
    that fails is NOT sealed, its tile shows "Held", and it is listed in
    held_now.json for the publisher's alert email
  - seals passing pages with the public key -> apps/<slug>.sealed
  - rewrites apps/manifest.json (apps gone from Drive drop off the site)
  - prints CHANGED or UNCHANGED, so the publisher commits only when needed
Client names are checked again in the Action against the BLOCKED_NAMES secret.
"""
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import privacy  # noqa: E402
import seal  # noqa: E402

APPS = os.path.join(HERE, "..", "apps")
ORDER = ["PM Dashboard", "SCVD Trade Report", "Equity Research List", "Mission Control"]


def slugify(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or "app"


def main(dl_dir, meta_path):
    with open(meta_path) as f:
        meta = [m for m in json.load(f) if m["name"].lower().endswith(".html")
                and not m["name"].lower().endswith(".artifact.html")]
    man_path = os.path.join(APPS, "manifest.json")
    old = {}
    if os.path.exists(man_path):
        with open(man_path) as f:
            old = {a["slug"]: a for a in json.load(f).get("apps", [])}
    with open(seal.PUB_PATH) as f:
        pub = seal.b64d(f.read().strip())

    apps, held_now, changed = [], [], False
    for m in meta:
        title = m["name"][:-5].strip()
        slug = slugify(title)
        with open(os.path.join(dl_dir, m["name"]), "rb") as f:
            raw = f.read()
        digest = hashlib.sha256(raw).hexdigest()
        prev = old.get(slug, {})
        entry = {"slug": slug, "title": title, "file": f"{slug}.sealed",
                 "updated": m.get("modifiedTime", ""), "drive_id": m.get("id", ""), "sha256": digest}
        same = prev.get("sha256") == digest
        if same and not prev.get("held") and os.path.exists(os.path.join(APPS, entry["file"])):
            apps.append(prev)  # unchanged since last publish
            continue
        hits = privacy.check(raw.decode("utf-8", errors="replace"), title)
        if hits and same and prev.get("held"):
            apps.append(prev)  # still held, same file: no new commit, no repeat alert
            continue
        changed = True
        if hits:
            reason = "; ".join(f"{a} ({b})" for a, b in hits)
            entry.update(held=True, held_reason=reason)
            held_now.append({"title": title, "drive_id": entry["drive_id"], "reason": reason})
        else:
            with open(os.path.join(APPS, entry["file"]), "w") as f:
                json.dump(seal.seal_bytes(raw, pub), f)
        apps.append(entry)

    keep = {a["slug"] for a in apps}
    for slug in old:
        if slug not in keep:
            changed = True
            p = os.path.join(APPS, f"{slug}.sealed")
            if os.path.exists(p):
                os.remove(p)
    rank = lambda a: (ORDER.index(a["title"]) if a["title"] in ORDER else len(ORDER), a["title"].lower())
    apps.sort(key=rank)
    if changed or not os.path.exists(man_path):
        with open(man_path, "w") as f:
            json.dump({"published": datetime.now(timezone.utc).isoformat(timespec="seconds"), "apps": apps}, f, indent=1)
            f.write("\n")
    with open("held_now.json", "w") as f:
        json.dump(held_now, f, indent=1)
    print("CHANGED" if changed else "UNCHANGED")
    for h in held_now:
        print(f"HELD: {h['title']} - {h['reason']}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])

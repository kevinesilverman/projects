# projects.kevinsilverman.com — Madison Apps

Kevin's phone web apps, behind the same passcode lock as sched.kevinsilverman.com.
Google Drive folder **Madison Apps** (`1BHj9XnXH1MM49pCSCoOuVjpgD6QDlEit`) is the source and the backup.
Nothing readable is ever committed here: this repo is public, so every page in it is sealed.

## Layout
```
apps/manifest.json        list of apps: title, slug, Drive id, Drive modified time, held flag
apps/<slug>.sealed        each app page, sealed with keys/apps_public.b64
keys/apps_public.b64      public sealing key (safe to publish; it can only lock, not unlock)
scripts/stage_apps.py     publisher step: privacy pre-check + seal + manifest
scripts/seal.py           X25519 + AES-GCM sealing (seal / open / keygen)
scripts/privacy.py        privacy gate (account numbers, client names; dollar amounts always allowed)
scripts/build_site.py     Action step: open, re-check, passcode-encrypt, build home page
.github/workflows/publish.yml   build + deploy to GitHub Pages on every push to apps/
docs/PUBLISHER.md         exact steps the scheduled publisher follows
```

## How a page gets published
1. An agent (Alvin, Rob, Apps refresh, Mission Control) writes `<Name>.html` to the Madison Apps folder.
2. The **Madison Apps publisher** scheduled task (daily 7:52 am, 5:52 pm, 6:52 pm, 7:52 pm CT) downloads every
   `.html` in that folder, runs the privacy gate, seals what passes, and pushes `apps/` here — only when something changed.
3. The push starts **Publish Madison apps**: it opens each sealed page, runs the privacy gate again (now including
   the `BLOCKED_NAMES` client list), encrypts each page with the passcode, builds the home page, and deploys.
4. A page that fails the gate is never published: its tile shows "Held", the publisher emails
   kevin.e.silverman@gmail.com, and the Action opens a GitHub issue (GitHub emails the same address).

## Repo secrets (Settings → Secrets and variables → Actions)
- `DASH_PASSCODE` — same passcode as sched
- `APPS_PRIVATE_KEY` — opens sealed pages (pairs with keys/apps_public.b64)
- `BLOCKED_NAMES` — optional; client names, one per line. Never commit names anywhere.

Privacy rule (Kevin, Nov 29 2026): dollar amounts are always fine on every page. Only personal identity info (account numbers, client names) is blocked; the PII scrub skill tokenizes that upstream without deleting data.

## URLs
- Home: https://projects.kevinsilverman.com/
- Each app: https://projects.kevinsilverman.com/<slug>/ (slug = file name, lower-case, hyphens)

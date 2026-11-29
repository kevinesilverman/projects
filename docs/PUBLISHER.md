# Publisher steps (followed by the "Madison Apps publisher" scheduled task)

Needs no secret. Credentials: the session's Google Drive connector (read) and the session's
GitHub connection to `kevinesilverman/projects` (push). Never put a token, key or passcode in a prompt or file.

1. `add_repo` kevinesilverman/projects (push), clone `--depth 1` to /home/claude/projects,
   `pip install --break-system-packages -q cryptography`.
2. Drive: `search_files` with `parentId = '1BHj9XnXH1MM49pCSCoOuVjpgD6QDlEit' and trashed = false`.
   Keep files whose title ends in `.html` (skip `.artifact.html`, `.md`, `.pdf`, folders).
3. Compare each file's `modifiedTime` with `updated` for the same title in `apps/manifest.json`.
   If every file matches and no title was added or removed, stop: "no change".
4. Download each `.html` with `download_file_content`; the tool saves it to a local path.
   Copy it to `/tmp/dl/<exact Drive title>`. Write `/tmp/meta.json`:
   `[{"name": "<title>", "id": "<id>", "modifiedTime": "<modifiedTime>"}, ...]` for every `.html` file.
5. `python3 scripts/stage_apps.py /tmp/dl /tmp/meta.json` — prints CHANGED or UNCHANGED and any HELD lines.
6. If CHANGED: `git add apps && git commit -m "apps: <titles> (<date> CT)"`, then
   `git fetch --depth=50 origin main && git rebase origin/main` and `git -c push.negotiate=true push origin HEAD:main`.
   Retry once after a rebase if rejected. Never commit anything outside `apps/`.
7. If any HELD line is NEW this run (`held_now.json` non-empty): ONE email with the Gmail connector to
   kevin.e.silverman@gmail.com only, subject `Madison Apps - privacy hold - <title>`, body: which app, which rule
   (rule name and count only; never quote the matched value), the Drive link, "not published; fix the Drive copy".
8. On a failure (Drive or GitHub unreachable, script error): ONE email to kevin.e.silverman@gmail.com,
   subject `Madison Apps - publish failed <date>`, two lines on what failed. Never email anyone else.

Never change, rename or trash anything in Google Drive. Never edit other scheduled tasks.

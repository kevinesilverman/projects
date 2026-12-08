"""Build projects.kevinsilverman.com (runs in GitHub Actions only).

Input  : apps/manifest.json + apps/*.sealed (written by the publisher)
Secrets: APPS_PRIVATE_KEY (opens sealed pages), DASH_PASSCODE (lock screen),
         BLOCKED_NAMES (client names the privacy gate refuses; optional)
Output : _site/index.html (home tiles), _site/<slug>/index.html (each app),
         _site/CNAME, and held.json listing any app the privacy gate stopped.
Every page is AES-GCM encrypted under the passcode; nothing readable is served.
"""
import base64
import html
import io
import json
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import privacy  # noqa: E402
import seal  # noqa: E402

TZ = ZoneInfo("America/Chicago")
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
APPS = os.path.join(ROOT, "apps")
OUT = os.environ.get("OUT_DIR", "_site")
DOMAIN = "projects.kevinsilverman.com"
PBKDF2_ITER = 250000
NAVY, GOLD = "#1b2a5e", "#9c7a2e"
E = html.escape


def fail(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def icon_data_uri():
    img = Image.new("RGB", (180, 180), NAVY)
    d = ImageDraw.Draw(img)
    d.rectangle([10, 10, 169, 169], outline=GOLD, width=4)
    font = None
    for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
              "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf"):
        if os.path.exists(p):
            font = ImageFont.truetype(p, 74)
            break
    font = font or ImageFont.load_default()
    bb = d.textbbox((0, 0), "MP", font=font)
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    d.text(((180 - w) / 2 - bb[0], (180 - h) / 2 - bb[1]), "MP", fill="white", font=font)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()


def head(title, icon):
    return (f'<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
            f'<title>{E(title)}</title><meta name="robots" content="noindex, nofollow">'
            f'<meta name="theme-color" content="{NAVY}">'
            f'<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">'
            f'<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">'
            f'<meta name="apple-mobile-web-app-title" content="Madison Apps">'
            f'<link rel="apple-touch-icon" href="{icon}"><link rel="icon" type="image/png" href="{icon}">')


BASE_CSS = f"""*{{box-sizing:border-box}}
body{{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;background:#f6f4ef;color:#1d2230;-webkit-text-size-adjust:100%}}
@media (prefers-color-scheme:dark){{body{{background:#0e1220;color:#e8e6df}}}}"""

HOME_CSS = f"""header{{background:{NAVY};color:#fff;padding:calc(env(safe-area-inset-top) + 22px) 20px 18px;border-bottom:3px solid {GOLD}}}
header .eye{{font-size:.72rem;letter-spacing:.14em;text-transform:uppercase;color:#d9c79a}}
header h1{{font-family:Georgia,"Times New Roman",serif;font-weight:600;font-size:1.55rem;margin:4px 0 2px}}
header .sub{{font-size:.8rem;color:#c9cfe3}}
main{{max-width:640px;margin:0 auto;padding:16px 14px 40px;display:grid;grid-template-columns:1fr 1fr;gap:12px}}
a.tile,div.tile{{display:block;text-decoration:none;color:inherit;background:#fff;border:1px solid #e3ddcf;border-top:4px solid {NAVY};border-radius:14px;padding:14px 14px 12px;min-height:112px}}
a.tile:active{{transform:scale(.98)}}
.tile .nm{{font-family:Georgia,"Times New Roman",serif;font-weight:600;font-size:1.05rem;line-height:1.2;color:{NAVY}}}
.tile .up{{font-size:.76rem;color:#6b6f7b;margin-top:8px}}
.tile .dot{{display:inline-block;width:8px;height:8px;border-radius:50%;margin-right:6px;background:#2e8b57;vertical-align:1px}}
.tile.stale .dot{{background:#d19a1c}}.tile.held{{border-top-color:#b23b3b}}.tile.held .dot{{background:#b23b3b}}
@media (prefers-color-scheme:dark){{a.tile,div.tile{{background:#161c2e;border-color:#2a3250}}.tile .nm{{color:#e3d3a8}}.tile .up{{color:#9aa1b5}}}}
footer{{grid-column:1/-1;text-align:center;font-size:.72rem;color:#8a8d97;margin-top:10px}}"""

LOCK_CSS = f"""html,body{{height:100%}}
body{{display:flex;align-items:center;justify-content:center;padding:16px;background:{NAVY}}}
.lock{{width:100%;max-width:340px;background:#fff;border-top:4px solid {GOLD};border-radius:16px;padding:28px 22px;text-align:center;color:#1d2230}}
.logo{{width:64px;height:64px;border-radius:14px;display:block;margin:0 auto 14px}}
h1{{font-family:Georgia,serif;font-size:1.2rem;margin:0 0 4px;color:{NAVY}}}
p{{color:#6b6f7b;font-size:.88rem;margin:0 0 18px}}
input{{width:100%;font:inherit;font-size:1.1rem;text-align:center;padding:12px;border-radius:12px;border:1px solid #d6d1c4;outline:none}}
input:focus{{border-color:{GOLD}}}
button{{margin-top:12px;width:100%;font:inherit;font-weight:600;padding:12px;border:0;border-radius:12px;background:{NAVY};color:#fff}}
button:disabled{{opacity:.6}}
.msg{{min-height:1.2em;font-size:.83rem;margin-top:10px;color:#6b6f7b}}.msg.err{{color:#b23b3b}}
.rem{{display:flex;align-items:center;justify-content:center;gap:8px;margin-top:12px;font-size:.85rem;color:#6b6f7b}}
.rem input{{width:auto;margin:0;accent-color:{NAVY}}}
.un{{position:absolute;left:-9999px;width:1px;height:1px;opacity:0}}"""

# Same lock as sched: PBKDF2-SHA256 250k -> AES-GCM in the browser.
# Kevin, 2 Dec 2026: once per device, never again. A correct entry is
# remembered site-wide (localStorage + 1-year cookie) unless "Remember this
# device" is unticked (use that on a borrowed computer). The form lets the
# browser's password manager save and fill the passcode.
LOCK_JS = r"""(function(){
var SALT="__SALT__",IV="__IV__",CT="__CT__",ITER=__ITER__;
var K_CODE="mp_apps_code";
function b(s){return Uint8Array.from(atob(s),function(c){return c.charCodeAt(0)})}
function get(k){try{return localStorage.getItem(k)}catch(e){return null}}
function set(k,v){try{localStorage.setItem(k,v)}catch(e){}}
function del(k){try{localStorage.removeItem(k)}catch(e){}}
function ck(){var m=document.cookie.match(/(?:^|; )mp_apps_code=([^;]*)/);return m?decodeURIComponent(m[1]):null}
function setck(v){try{document.cookie="mp_apps_code="+encodeURIComponent(v)+"; Max-Age=31536000; Path=/; SameSite=Lax; Secure"}catch(e){}}
function delck(){try{document.cookie="mp_apps_code=; Max-Age=0; Path=/; SameSite=Lax; Secure"}catch(e){}}
async function unlock(code){
 var base=await crypto.subtle.importKey("raw",new TextEncoder().encode(code),"PBKDF2",false,["deriveKey"]);
 var key=await crypto.subtle.deriveKey({name:"PBKDF2",salt:b(SALT),iterations:ITER,hash:"SHA-256"},base,{name:"AES-GCM",length:256},false,["decrypt"]);
 var pt=await crypto.subtle.decrypt({name:"AES-GCM",iv:b(IV)},key,b(CT));
 return new TextDecoder().decode(pt);
}
function show(h){try{sessionStorage.setItem(K_CODE,window.__c||"")}catch(e){}document.open();document.write(h);document.close()}
var msg=document.getElementById("msg"),pc=document.getElementById("pc"),go=document.getElementById("go"),rm=document.getElementById("rm");
var saved=get(K_CODE)||ck(),sess=null;try{sess=sessionStorage.getItem(K_CODE)}catch(e){}
var auto=saved||sess;
if(auto){msg.textContent="Opening…";window.__c=auto;
 unlock(auto).then(function(h){if(saved){set(K_CODE,saved);setck(saved)}show(h)})
  .catch(function(){del(K_CODE);delck();try{sessionStorage.removeItem(K_CODE)}catch(e){}msg.textContent="";pc.focus()})}
document.getElementById("f").addEventListener("submit",function(e){
 e.preventDefault();var code=pc.value.trim();if(!code)return;
 go.disabled=true;msg.className="msg";msg.textContent="Checking…";
 unlock(code).then(function(h){
  if(!rm||rm.checked){set(K_CODE,code);setck(code)}else{del(K_CODE);delck()}
  window.__c=code;show(h);
 }).catch(function(){go.disabled=false;pc.value="";msg.className="msg err";msg.textContent="Incorrect password"});
});
if(!auto)pc.focus();
})();"""


def lock_page(inner_html, passcode, icon, title):
    salt, iv = os.urandom(16), os.urandom(12)
    key = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=PBKDF2_ITER).derive(passcode.encode())
    ct = AESGCM(key).encrypt(iv, inner_html.encode(), None)
    b64 = lambda x: base64.b64encode(x).decode()
    js = (LOCK_JS.replace("__SALT__", b64(salt)).replace("__IV__", b64(iv))
          .replace("__CT__", b64(ct)).replace("__ITER__", str(PBKDF2_ITER)))
    return (f"<!doctype html><html lang=\"en\"><head>{head(title, icon)}<style>{BASE_CSS}\n{LOCK_CSS}</style></head><body>"
            f"<form class=\"lock\" id=\"f\" method=\"post\" action=\"#\"><img class=\"logo\" src=\"{icon}\" alt=\"\">"
            f"<h1>{E(title)}</h1><p>Madison Partners &middot; enter password</p>"
            f"<input class=\"un\" type=\"text\" name=\"username\" value=\"madison\" autocomplete=\"username\" tabindex=\"-1\" aria-hidden=\"true\">"
            f"<input id=\"pc\" name=\"password\" type=\"password\" autocomplete=\"current-password\" autocapitalize=\"off\" spellcheck=\"false\" aria-label=\"Passcode\">"
            f"<button id=\"go\" type=\"submit\">Unlock</button>"
            f"<label class=\"rem\"><input id=\"rm\" type=\"checkbox\" checked> Remember this device</label><div class=\"msg\" id=\"msg\"></div></form>"
            f"<script>{js}</script></body></html>")


HOME_PILL = (f'<a href="/madison-research/" style="position:fixed;right:12px;bottom:calc(env(safe-area-inset-bottom) + 12px);z-index:2147483647;'
             f'background:{NAVY};color:#fff;border:1px solid {GOLD};border-radius:999px;padding:7px 13px;'
             f'font:600 13px -apple-system,Segoe UI,sans-serif;text-decoration:none;box-shadow:0 2px 8px rgba(0,0,0,.25)">&#8249; Research</a>')
HOME_APP = "madison-research"  # Kevin, 7 Dec 2026: the site opens straight into Madison Research; no tile page


def with_home_link(page):
    low = page.lower()
    i = low.rfind("</body>")
    return page[:i] + HOME_PILL + page[i:] if i >= 0 else page + HOME_PILL


def parse_time(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)
    except Exception:
        return None


def fmt_time(d):
    return d.strftime("%a %b ") + str(d.day) + ", " + d.strftime("%I:%M %p").lstrip("0") + " CT"


def render_home(tiles, now, icon):
    cards = []
    for t in tiles:
        up = parse_time(t.get("updated", ""))
        when = ("Updated " + fmt_time(up)) if up else "Update time unknown"
        stale = up is not None and (now - up).total_seconds() > 30 * 3600
        if t.get("held"):
            cards.append(f'<div class="tile held"><div class="nm">{E(t["title"])}</div>'
                         f'<div class="up"><span class="dot"></span>Held by privacy check. Last good copy not shown.</div></div>')
        else:
            cards.append(f'<a class="tile{" stale" if stale else ""}" href="/{E(t["slug"])}/"><div class="nm">{E(t["title"])}</div>'
                         f'<div class="up"><span class="dot"></span>{E(when)}</div></a>')
    body = "".join(cards) or '<div class="tile"><div class="nm">No apps yet</div><div class="up">The first publish will add them.</div></div>'
    return (f"<!doctype html><html lang=\"en\"><head>{head('Madison Apps', icon)}<style>{BASE_CSS}\n{HOME_CSS}</style></head><body>"
            f"<header><div class=\"eye\">Madison Partners</div><h1>Madison Apps</h1>"
            f"<div class=\"sub\">Built {E(fmt_time(now))}</div></header>"
            f"<main>{body}<footer>Private &middot; accounts shown as KP and S only &middot; source: Google Drive, Madison Apps</footer></main></body></html>")


def main():
    passcode = os.environ.get("DASH_PASSCODE", "").strip()
    if not passcode:
        fail("DASH_PASSCODE secret is not set")
    priv = seal.private_key()
    with open(os.path.join(APPS, "manifest.json")) as f:
        manifest = json.load(f)
    now = datetime.now(TZ)
    icon = icon_data_uri()
    os.makedirs(OUT, exist_ok=True)
    tiles, held = [], []
    for app in manifest.get("apps", []):
        slug, title = app["slug"], app["title"]
        tile = {"slug": slug, "title": title, "updated": app.get("updated", "")}
        if app.get("held"):
            tile["held"] = True
            held.append({"title": title, "reason": app.get("held_reason", "privacy check at publisher")})
            tiles.append(tile)
            continue
        try:
            with open(os.path.join(APPS, app["file"])) as f:
                page = seal.open_bytes(json.load(f), priv).decode("utf-8")
        except Exception as e:  # unreadable sealed file: hold it, keep building the rest
            tile["held"] = True
            held.append({"title": title, "reason": f"could not open sealed file ({type(e).__name__})"})
            tiles.append(tile)
            continue
        hits = privacy.check(page, title)
        if hits:
            tile["held"] = True
            held.append({"title": title, "reason": "; ".join(f"{a} ({b})" for a, b in hits)})
            tiles.append(tile)
            continue
        os.makedirs(os.path.join(OUT, slug), exist_ok=True)
        with open(os.path.join(OUT, slug, "index.html"), "w") as f:
            f.write(lock_page(page if slug == HOME_APP else with_home_link(page), passcode, icon, title))
        tiles.append(tile)
    # The tile list survives, locked, at /apps/ as a quiet fallback; the front door goes straight to Madison Research.
    os.makedirs(os.path.join(OUT, "apps"), exist_ok=True)
    with open(os.path.join(OUT, "apps", "index.html"), "w") as f:
        f.write(lock_page(render_home(tiles, now, icon), passcode, icon, "Madison Apps"))
    with open(os.path.join(OUT, "index.html"), "w") as f:
        f.write('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Madison Research</title>'
                '<meta name="robots" content="noindex"><meta http-equiv="refresh" content="0;url=/madison-research/">'
                '<script>location.replace("/madison-research/"+location.hash)</script></head>'
                '<body><a href="/madison-research/">Madison Research</a></body></html>')
    with open(os.path.join(OUT, "CNAME"), "w") as f:
        f.write(DOMAIN + "\n")
    with open(os.path.join(OUT, ".nojekyll"), "w") as f:
        f.write("")
    with open("held.json", "w") as f:
        json.dump(held, f, indent=1)
    print(f"Built {len(tiles) - len(held)} app(s); held {len(held)}.")


if __name__ == "__main__":
    main()

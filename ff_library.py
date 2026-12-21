#!/usr/bin/env python3
"""NIROB FF Library: an auto-updating Free Fire item website.

Run:    python ff_library.py
Open:   http://127.0.0.1:8000
No extra packages needed.

Item list: 0xMe/ItemID2 (non-commercial use, credit the creator).
"""
import gzip
import io
import json
import os
import threading
import time
import urllib.error
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlparse

GH = "https://raw.githubusercontent.com/"
DATA_URL = GH + "0xMe/ItemID2/main/assets/data/itemData.json"
BANNERS = GH + "90xExe/FreeFireAllIconBy90x/main/BANNERS/"
ICONS = GH + "ShahGCreator/icon/main/PNG/"
CDN = "https://cdn.jsdelivr.net/gh/ShahGCreator/icon@main/PNG/"
PNGS = GH + "0xme/ff-resources/refs/heads/main/pngs/300x300/"

HOST = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
UPDATE_EVERY = 600           # auto check every 10 minutes
PAGE_SIZE = 60
SERVERLESS = bool(os.environ.get("VERCEL"))
ZIP_LIMIT = 100 if SERVERLESS else 500   # images per ZIP (Vercel allows 4.5 MB replies)
CACHE = "/tmp/ff_cache" if SERVERLESS else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "ff_cache")

CATS = {
    "all": None, "new": None,
    "avatars": ("collectionType", "HEADPIC"),
    "banners": ("collectionType", "BANNER"),
    "characters": ("itemType", "AVATAR"),
    "clothes": ("itemType", "CLOTHES"),
    "bundles": ("itemType", "BUNDLE"),
    "weapons": ("collectionType", "WEAPON_SKIN"),
    "emotes": ("collectionType", "EMOTE"),
    "pets": ("itemType", "PET"),
    "vehicles": ("collectionType", "VEHICLE_SKIN"),
    "parachutes": ("collectionType", "PARACHUTE"),
    "backpacks": ("collectionType", "GAMEBAG"),
    "crates": ("itemType", "TREASUREBOX"),
}

HIDE_IN_ALL = {"DEBRIS", "TREASUREBOX", "VIRTUAL", "OPTIONAL_BUNDLE"}  # still searchable
state = {"items": [], "new": set(), "updated": 0, "checked": 0, "error": "", "added": 0}
check_lock = threading.Lock()
zip_lock = threading.Lock()


def get(url, headers=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", **(headers or {})})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read(), r.headers


def read_json(name, default):
    try:
        with open(os.path.join(CACHE, name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_file(name, data):
    path = os.path.join(CACHE, name)
    with open(path + ".part", "wb") as f:
        f.write(data)
    os.replace(path + ".part", path)


def use(items):
    # Generic items that share one placeholder icon (like the red box) go last.
    counts = {}
    for x in items:
        counts[x.get("icon")] = counts.get(x.get("icon"), 0) + 1
    generic = lambda x: counts[x.get("icon")] > 20 or x.get("icon") == "unname"
    items.sort(key=lambda x: (generic(x), -int(x["itemID"])))
    state["items"] = items


def load_cache():
    os.makedirs(CACHE, exist_ok=True)
    items = read_json("items.json", [])
    if items:
        use(items)
        meta = read_json("meta.json", {})
        state["new"] = set(meta.get("new", []))
        state["updated"] = meta.get("updated", 0)


def update():
    """Download the item list only if it changed."""
    with check_lock:
        _update()


def _update():
    meta = read_json("meta.json", {})
    headers = {}
    if state["items"] and meta.get("etag"):
        headers["If-None-Match"] = meta["etag"]
    try:
        raw, h = get(DATA_URL, headers)
        items = [x for x in json.loads(raw) if str(x.get("itemID", "")).isdigit()]
        if not items:
            raise ValueError("empty item list")
        old = {x["itemID"] for x in state["items"]}
        added = {x["itemID"] for x in items} - old if old else set()
        state["added"] = len(added)
        if added:
            state["new"] = added
        write_file("items.json", raw)
        use(items)
        state["updated"] = int(time.time())
        write_file("meta.json", json.dumps({
            "etag": h.get("ETag"), "updated": state["updated"],
            "new": sorted(state["new"])}).encode())
        print(f"Updated: {len(items)} items, {len(added)} new")
        state["error"] = ""
    except urllib.error.HTTPError as e:
        state["error"] = "" if e.code == 304 else f"Update failed: {e}"
    except Exception as e:
        state["error"] = f"Update failed: {e}"
    state["checked"] = int(time.time())
    if state["error"]:
        print(state["error"])


def ensure_fresh():
    """On Vercel there is no background thread, so check on requests instead."""
    if not SERVERLESS:
        return
    if not state["items"]:
        load_cache()
    if not state["items"] or time.time() - state["checked"] > UPDATE_EVERY:
        update()


def updater():
    while True:
        update()
        time.sleep(UPDATE_EVERY if state["items"] else 30)


def search(q):
    one = lambda k: q.get(k, [""])[0]
    cat, text, rare = one("cat") or "all", one("q").lower().strip(), one("rare")
    rule = CATS.get(cat)
    out = []
    for x in state["items"]:
        if cat == "all" and not text and x.get("itemType") in HIDE_IN_ALL:
            continue
        if cat == "new" and x["itemID"] not in state["new"]:
            continue
        if rule and x.get(rule[0]) != rule[1]:
            continue
        if rare and x.get("Rare") != rare:
            continue
        if text and text not in f'{x["itemID"]} {x.get("description", "")} {x.get("icon", "")}'.lower():
            continue
        out.append(x)
    return out


def image_urls(x):
    i, icon = x["itemID"], x.get("icon", "")
    urls = [BANNERS + f"{i}.png"] if x.get("collectionType") == "BANNER" else []
    urls.append(ICONS + f"{i}.png")
    if icon and icon != "unname":
        urls.append(PNGS + quote(icon) + ".png")
    urls.append(CDN + f"{i}.png")
    return urls


def public(x):
    return {"id": x["itemID"], "name": x.get("description") or x.get("icon", ""),
            "about": x.get("description2", ""), "icon": x.get("icon", ""),
            "rare": x.get("Rare", "NONE"), "type": x.get("itemType", ""),
            "coll": x.get("collectionType", ""), "new": x["itemID"] in state["new"],
            "img": image_urls(x)}


def fetch_image(x):
    for url in image_urls(x):
        try:
            return f'{x["itemID"]}.png', get(url)[0]
        except Exception:
            pass
    return None


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>NIROB FF Library</title><style>
:root{--bg:#090a10;--card:#141622;--line:#262a3d;--text:#eef0f8;--dim:#8d93ab;--a:#ffb020;--b:#ff4d2e}
*{box-sizing:border-box;margin:0;padding:0}
body{background:radial-gradient(900px 400px at 50% -100px,#3a1c0c,transparent),var(--bg);color:var(--text);font:15px system-ui,sans-serif;min-height:100vh}
.wrap{max-width:1100px;margin:auto;padding:18px 14px 50px}
h1{font-size:clamp(26px,7vw,44px);font-weight:900;font-style:italic;text-align:center;background:linear-gradient(90deg,var(--a),var(--b));-webkit-background-clip:text;background-clip:text;color:transparent;padding-right:4px}
#info{text-align:center;color:var(--dim);font-size:12px;margin:6px 0 16px}
.bar{position:sticky;top:0;z-index:2;background:#090a10ee;backdrop-filter:blur(10px);padding:8px 0}
.row{display:flex;gap:8px}
input,select,button{background:var(--card);border:1px solid var(--line);color:var(--text);border-radius:12px;padding:11px 14px;font:inherit}
input{flex:1;min-width:0}input:focus{outline:2px solid var(--a)}
button{cursor:pointer;font-weight:600}
.main{background:linear-gradient(90deg,var(--a),var(--b));border:0;color:#190a02}
.chips{display:flex;gap:7px;overflow-x:auto;padding-top:9px;scrollbar-width:none}
.chips button{white-space:nowrap;border-radius:30px;padding:7px 14px;text-transform:capitalize;font-size:13px}
.chips button.on{background:var(--a);color:#190a02;border-color:var(--a)}
.tools{display:flex;justify-content:space-between;align-items:center;margin:12px 0;color:var(--dim);font-size:13px;gap:8px}
#grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(100px,1fr))}
#grid.wide{grid-template-columns:repeat(auto-fill,minmax(160px,1fr))}
.item{position:relative;background:linear-gradient(160deg,#191c2b,var(--c,#20243a) 180%);border:1px solid var(--line);border-bottom:3px solid var(--c,#555);border-radius:14px;padding:8px;cursor:pointer;transition:.15s;overflow:hidden}
.item:hover{transform:translateY(-4px);box-shadow:0 8px 24px -8px var(--c,#555)}
.item img{width:100%;aspect-ratio:1;object-fit:contain;display:block}
.wide .item img{aspect-ratio:11/3}
.item p{font-size:11px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:6px;text-align:center}
.tag{position:absolute;top:4px;left:4px;background:var(--b);border-radius:6px;font-size:9px;font-weight:800;padding:2px 5px}
#more{display:block;margin:20px auto}
dialog{margin:auto;width:min(420px,94vw);background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:20px;padding:20px;text-align:center}
dialog::backdrop{background:#000c;backdrop-filter:blur(5px)}
dialog img{width:100%;max-height:260px;object-fit:contain;margin-bottom:12px}
dialog p{color:var(--dim);margin:8px 0;font-size:13px;overflow-wrap:anywhere}
dialog .row{justify-content:center;flex-wrap:wrap;margin-top:12px}
#toast{position:fixed;left:50%;bottom:24px;transform:translate(-50%,90px);background:linear-gradient(90deg,var(--a),var(--b));color:#190a02;font-weight:700;padding:12px 20px;border-radius:30px;transition:.3s;z-index:9;max-width:92vw;text-align:center}#toast.show{transform:translate(-50%,0)}
footer{text-align:center;color:var(--dim);font-size:11px;margin-top:30px}
</style></head><body><div class="wrap">
<h1>NIROB FF LIBRARY</h1><div id="info">Loading...</div>
<div class="bar"><div class="row">
<input id="q" type="search" placeholder="Search name, icon or item ID">
<select id="rare"><option value="">All rare</option></select></div>
<div class="chips" id="chips"></div></div>
<div class="tools"><span id="count"></span><span><button id="chk">Check now</button> <button class="main" id="zip">Download ZIP</button></span></div>
<div id="grid"></div><button id="more" hidden>Load more</button>
<footer>Fan-made library. Game assets belong to Garena. Item data: 0xMe/ItemID2.</footer></div>
<div id="toast"></div><dialog id="box"><img id="bimg" alt=""><h2 id="bname"></h2><p id="babout"></p><p id="bmeta"></p>
<div class="row"><button id="copy">Copy ID</button><button class="main" id="save">Download</button><button id="close">Close</button></div></dialog>
<script>
const $=id=>document.getElementById(id);
const colors={WHITE:'#9aa0b4',GREEN:'#3ecf6e',BLUE:'#2f9bff',PURPLE:'#a855f7',PURPLE_PLUS:'#e040fb',ORANGE:'#ff9f1c',ORANGE_PLUS:'#ff7a00',RED:'#ff3b3b'};
let cat='all',page=0,total=0,ticket=0,current,stamp=0;
Object.keys(colors).forEach(r=>$('rare').add(new Option(r.replace('_PLUS','+'),r)));
CATS.forEach(c=>{const b=document.createElement('button');b.textContent=c;b.className=c==cat?'on':'';
 b.onclick=()=>{cat=c;[...$('chips').children].forEach(x=>x.className=x==b?'on':'');load(true)};$('chips').append(b)});
const params=()=>new URLSearchParams({cat,q:$('q').value,rare:$('rare').value,page});
function setImg(img,list){let n=0;img.onerror=()=>{if(++n<list.length)img.src=list[n];else{img.onerror=null;img.removeAttribute('src')}};img.src=list[0]}
async function load(reset){
 const mine=++ticket;if(reset)page=0;
 let d;try{d=await(await fetch('/api/items?'+params())).json()}catch(e){$('count').textContent='Server not reachable';return}
 if(mine!=ticket)return;
 if(reset)$('grid').textContent='';
 $('grid').className=cat=='banners'?'wide':'';
 total=d.total;$('count').textContent=total.toLocaleString()+' items';
 for(const x of d.items){
  const el=document.createElement('div');el.className='item';el.style.setProperty('--c',colors[x.rare]||'#555');
  const img=document.createElement('img');img.loading='lazy';img.alt=x.name;setImg(img,x.img);
  const p=document.createElement('p');p.textContent=x.name;el.append(img,p);
  if(x.new){const t=document.createElement('span');t.className='tag';t.textContent='NEW';el.append(t)}
  el.onclick=()=>open_(x);$('grid').append(el)}
 $('more').hidden=(page+1)*d.size>=total}
function open_(x){current=x;setImg($('bimg'),x.img);$('bname').textContent=x.name;$('babout').textContent=x.about;
 $('bmeta').textContent=`ID ${x.id} · ${x.rare} · ${x.type} · ${x.icon}`;$('copy').textContent='Copy ID';$('box').showModal()}
$('close').onclick=()=>$('box').close();
$('copy').onclick=()=>navigator.clipboard.writeText(current.id).then(()=>$('copy').textContent='Copied');
$('save').onclick=()=>location.href='/image?id='+current.id;
$('more').onclick=()=>{page++;load()};
let timer;$('q').oninput=()=>{clearTimeout(timer);timer=setTimeout(()=>load(true),300)};
$('rare').onchange=()=>load(true);
$('zip').onclick=()=>{if(!total)return;
 if(total>LIMIT&&!confirm(`ZIP takes the newest ${LIMIT} of ${total}. Continue?`))return;
 location.href='/zip?'+params()};
function toast(t){$('toast').textContent=t;$('toast').className='show';setTimeout(()=>$('toast').className='',4500)}
function apply(s,manual){
 $('info').textContent=s.total?`${s.total.toLocaleString()} items · auto check every 10 min · last check ${new Date(s.checked*1000).toLocaleTimeString()}`:(s.error||'First download of item list...');
 if(s.total&&s.updated!=stamp){const first=!stamp;stamp=s.updated;load(true);
  if(!first&&s.added)toast(s.added+' new items added!')}
 else if(manual)toast(s.error||'No new items. Library is up to date.')}
async function status(path,manual){
 try{const s=await(await fetch(path||'/api/status')).json();apply(s,manual);
  if(!path)setTimeout(status,s.total?30000:3000)}catch(e){if(!path)setTimeout(status,5000)}}
$('chk').onclick=async()=>{$('chk').disabled=true;$('chk').textContent='Checking...';
 await status('/api/check',true);$('chk').disabled=false;$('chk').textContent='Check now'};
status();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send(self, body, ctype, filename=None, code=200):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if ctype.startswith(("text/", "application/json")) and \
                "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body)
            self.send_header("Content-Encoding", "gzip")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj):
        self.send(json.dumps(obj).encode(), "application/json")

    def text(self, msg, code):
        self.send(msg.encode(), "text/plain; charset=utf-8", code=code)

    def do_GET(self):
        url = urlparse(self.path)
        q = parse_qs(url.query)
        # On Vercel the real address arrives as ?path=/... (see vercel.json)
        route = q.pop("path", [None])[0] or url.path
        if route in ("/api/index", "/api/index.py", ""):
            route = "/"
        if route.startswith(("/api/", "/zip", "/image")):
            ensure_fresh()
        if route == "/":
            head = f"<script>const CATS={json.dumps(list(CATS))},LIMIT={ZIP_LIMIT};</script>"
            page = PAGE.replace("<script>", head + "<script>", 1)
            self.send(page.encode(), "text/html; charset=utf-8")
        elif route == "/api/status":
            self.json({"total": len(state["items"]), "updated": state["updated"],
                       "checked": state["checked"], "error": state["error"],
                       "added": state["added"]})
        elif route == "/api/check":
            if time.time() - state["checked"] > 20:
                update()
            self.json({"total": len(state["items"]), "updated": state["updated"],
                       "checked": state["checked"], "error": state["error"],
                       "added": state["added"]})
        elif route == "/api/items":
            found = search(q)
            n = q.get("page", ["0"])[0]
            start = (int(n) if n.isdigit() else 0) * PAGE_SIZE
            self.json({"total": len(found), "size": PAGE_SIZE,
                       "items": [public(x) for x in found[start:start + PAGE_SIZE]]})
        elif route == "/image":
            wanted = q.get("id", [""])[0]
            item = next((x for x in state["items"] if x["itemID"] == wanted), None)
            got = item and fetch_image(item)
            if got:
                self.send(got[1], "image/png", got[0])
            else:
                self.text("No image for this item", 404)
        elif route == "/zip":
            self.send_zip(q)
        else:
            self.text("Not found", 404)

    def send_zip(self, q):
        if not zip_lock.acquire(blocking=False):
            return self.text("Another ZIP is being made. Try again soon.", 429)
        try:
            buf, count = io.BytesIO(), 0
            with ThreadPoolExecutor(12) as pool, zipfile.ZipFile(buf, "w") as z:
                for got in pool.map(fetch_image, search(q)[:ZIP_LIMIT]):
                    if got:
                        z.writestr(*got)
                        count += 1
            if not count:
                return self.text("No images found", 404)
            cat = q.get("cat", ["all"])[0]
            cat = cat if cat in CATS else "all"
            self.send(buf.getvalue(), "application/zip", f"NIROBxBANNERS_{cat}.zip")
        finally:
            zip_lock.release()

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    load_cache()
    threading.Thread(target=updater, daemon=True).start()
    print(f"Open http://127.0.0.1:{PORT} in your browser (Ctrl+C to stop)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

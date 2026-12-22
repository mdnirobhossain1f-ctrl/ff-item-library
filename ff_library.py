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

# key: (label, {"coll": collectionType values, "type": itemType values})
CATS = {
    "all": ("All", None),
    "new": ("New", None),
    "favorites": ("Favorites", None),
    "avatars": ("Avatars", {"coll": {"HEADPIC", "AVATAR_FRAME"}}),
    "banners": ("Banners", {"coll": {"BANNER"}}),
    "characters": ("Characters", {"type": {"AVATAR"}}),
    "clothes": ("Clothes", {"type": {"CLOTHES"}}),
    "bundles": ("Bundles", {"type": {"BUNDLE", "OPTIONAL_BUNDLE"}}),
    "weapons": ("Weapons", {"coll": {"WEAPON_SKIN"}}),
    "emotes": ("Emotes", {"coll": {"EMOTE", "SUPER_EMOTE", "TRANSFORM_EMOTE", "GROUPANIM"}}),
    "pets": ("Pets", {"type": {"PET", "SPARK_PET"}}),
    "vehicles": ("Vehicles", {"coll": {"VEHICLE_SKIN"}}),
    "skates": ("Skateboards", {"coll": {"SKATE"}}),
    "parachutes": ("Parachutes", {"coll": {"PARACHUTE"}}),
    "backpacks": ("Backpacks", {"coll": {"GAMEBAG"}}),
    "crates": ("Crates", {"coll": {"LOOTBOX"}, "type": {"TREASUREBOX", "LOADOUTBOX"}}),
    "titles": ("Titles", {"coll": {"TITLE"}}),
    "pins": ("Pins", {"coll": {"PIN"}}),
    "music": ("Music", {"coll": {"MUSIC"}}),
    "chat": ("Quick chat", {"coll": {"QUICK_CHAT"}}),
    "photos": ("Photo items", {"coll": {"PHOTO_STICKER", "PHOTO_GROUP_TEMPLATE", "PHOTO_FRAME"},
                               "type": {"STICKER"}}),
    "effects": ("Effects", {"coll": {"FLIGHT", "FINAL_SHOT", "FINISH_MOVE", "LOADING_CARD",
                                     "SKILL_SKIN", "ACTION_FIRST_AID_KIT", "ACTION_FALL",
                                     "ACTION_CROSS_WINDOW"}, "type": {"TAILOR_EFFECT"}}),
    "fragments": ("Fragments", {"type": {"DEBRIS", "EP_DEBRIS"}}),
}
RARITY = {"WHITE": 0, "GREEN": 1, "BLUE": 2, "PURPLE": 3, "PURPLE_PLUS": 4,
          "ORANGE": 5, "ORANGE_PLUS": 6, "RED": 7}

HIDE_IN_ALL = {"DEBRIS", "TREASUREBOX", "VIRTUAL", "OPTIONAL_BUNDLE"}  # still searchable
state = {"index": {}, "counts": None, "items": [], "new": set(), "updated": 0, "checked": 0, "error": "", "added": 0}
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
    for x in items:
        x["_g"] = generic(x)
    items.sort(key=lambda x: (x["_g"], -int(x["itemID"])))
    state["items"] = items
    state["index"] = {x["itemID"]: x for x in items}
    state["counts"] = None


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
    ids = {i for i in one("ids").split(",") if i}
    rule = CATS.get(cat, (0, None))[1]
    hide = one("hide") != "0"
    out = []
    for x in state["items"]:
        if cat == "favorites" and x["itemID"] not in ids:
            continue
        if cat == "all" and hide and not text and x.get("itemType") in HIDE_IN_ALL:
            continue
        if cat == "new" and x["itemID"] not in state["new"]:
            continue
        if rule and not (x.get("collectionType") in rule.get("coll", ()) or
                         x.get("itemType") in rule.get("type", ())):
            continue
        if rare and x.get("Rare") != rare:
            continue
        if text and text not in f'{x["itemID"]} {x.get("description", "")} {x.get("icon", "")}'.lower():
            continue
        out.append(x)
    sort = one("sort")
    if sort == "old":
        out.sort(key=lambda x: (x["_g"], int(x["itemID"])))
    elif sort == "az":
        out.sort(key=lambda x: (x["_g"], (x.get("description") or "~").lower()))
    elif sort == "rare":
        out.sort(key=lambda x: (x["_g"], -RARITY.get(x.get("Rare"), -1), -int(x["itemID"])))
    return out


def cat_counts():
    if state["counts"] is None:
        out = {"all": len(state["items"]), "new": len(state["new"])}
        for k, (label, rule) in CATS.items():
            if rule:
                out[k] = sum(1 for x in state["items"]
                             if x.get("collectionType") in rule.get("coll", ())
                             or x.get("itemType") in rule.get("type", ()))
        state["counts"] = out
    return state["counts"]


IMG_CACHE = {}


def item_image(item_id):
    """Image bytes for any numeric item ID (also IDs not in the list yet)."""
    if item_id in IMG_CACHE:
        return IMG_CACHE[item_id]
    item = state["index"].get(item_id) or {"itemID": item_id}
    got = fetch_image(item)
    if got:
        if len(IMG_CACHE) > 300:
            IMG_CACHE.pop(next(iter(IMG_CACHE)))
        IMG_CACHE[item_id] = got[1]
        return got[1]
    return None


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
<meta name="theme-color" content="#090a10">
<title>NIROB FF Library</title><script>try{document.documentElement.dataset.theme=JSON.parse(localStorage.getItem("theme"))||"fire"}catch(e){}</script><style>
:root{--bg:#07080d;--card:#12141f;--card2:#191c2b;--line:#252941;--text:#eef0f8;--dim:#8d93ab;--a:#ffb020;--b:#ff4d2e;--min:110px;--on:#190a02;--g1:#ff4d2e55;--g2:#6d28d944;--glass:#ffffff0d;--barbg:#07080df0;--img:#0006}
*{box-sizing:border-box;margin:0;padding:0}
html{scroll-behavior:smooth}
body{background:var(--bg);color:var(--text);font:15px system-ui,sans-serif;min-height:100vh;transition:background .6s,color .6s}
body::before{content:"";position:fixed;inset:-25%;z-index:-1;pointer-events:none;background:radial-gradient(circle at 22% 18%,var(--g1),transparent 38%),radial-gradient(circle at 82% 55%,var(--g2),transparent 38%);animation:drift 20s ease-in-out infinite alternate}
@keyframes drift{to{transform:translate(4%,6%) rotate(8deg) scale(1.12)}}
.wrap{max-width:1200px;margin:auto;padding:22px 14px 70px}
header{text-align:center}
h1{font-size:clamp(28px,7vw,50px);font-weight:900;font-style:italic;letter-spacing:.5px;background:linear-gradient(90deg,var(--a),var(--b));-webkit-background-clip:text;background-clip:text;color:transparent;padding-right:6px;line-height:1.1}
.sub{color:var(--dim);font-size:13px;margin-top:4px}
.pills{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin:14px 0 6px}
.pill{background:var(--glass);border:1px solid var(--line);border-radius:30px;padding:6px 14px;font-size:12px;color:var(--dim)}
.pill b{color:var(--text)}
.dot{display:inline-block;width:8px;height:8px;border-radius:50%;background:#3ecf6e;margin-right:6px;animation:pulse 1.6s infinite}
@keyframes pulse{50%{opacity:.25}}
.bar{position:sticky;top:0;z-index:5;background:var(--barbg);backdrop-filter:blur(12px);padding:10px 0 8px;margin-top:8px}
.search{position:relative}
.search input{width:100%;padding-right:42px}
#clr{position:absolute;right:6px;top:50%;transform:translateY(-50%);border:0;background:none;color:var(--dim);font-size:18px;padding:6px 10px;display:none}
input,select,button{background:var(--card);border:1px solid var(--line);color:var(--text);border-radius:12px;padding:10px 14px;font:inherit}
input:focus,select:focus{outline:2px solid var(--a)}
button{cursor:pointer;font-weight:600;transition:.15s}
button:hover{border-color:#4a5075}
.main{background:linear-gradient(90deg,var(--a),var(--b));border:0;color:var(--on)}
.chips{display:flex;gap:7px;overflow-x:auto;padding-top:9px;scrollbar-width:none}
.chips button{white-space:nowrap;border-radius:30px;padding:7px 14px;font-size:13px}
.chips button.on{background:var(--a);color:var(--on);border-color:var(--a)}
.tools{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:14px 0}
.tools .count{color:var(--dim);font-size:13px;margin-right:auto}
.tools select{padding:8px 10px;font-size:13px;border-radius:10px}
.seg{display:flex}
.seg button{border-radius:0;padding:8px 12px;font-size:13px}
.seg button:first-child{border-radius:10px 0 0 10px}.seg button:last-child{border-radius:0 10px 10px 0}
.seg button.on{background:var(--a);color:var(--on);border-color:var(--a)}
.chk{display:flex;align-items:center;gap:6px;color:var(--dim);font-size:13px;cursor:pointer}
.chk input{width:16px;height:16px;padding:0;accent-color:var(--a)}
.tools .btns{display:flex;gap:8px}
.tools .btns button{padding:8px 14px;font-size:13px}
#grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(var(--min),1fr))}
#grid.wide{grid-template-columns:repeat(auto-fill,minmax(calc(var(--min)*1.7),1fr))}
.item{position:relative;background:linear-gradient(160deg,var(--card2),var(--c,#20243a) 220%);border:1px solid var(--line);border-bottom:3px solid var(--c,#555);border-radius:14px;padding:8px;cursor:pointer;transition:.18s;overflow:hidden;animation:in .35s both}
@keyframes in{from{opacity:0;transform:translateY(8px)}}
.item:hover{transform:translateY(-4px);box-shadow:0 10px 26px -10px var(--c,#555)}
.item img{width:100%;aspect-ratio:1;object-fit:contain;display:block;background:var(--img);border-radius:8px}
.wide .item img{aspect-ratio:11/3}
.item p{font-size:11px;color:var(--dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:6px;text-align:center}
.tag{position:absolute;top:5px;left:5px;background:var(--b);border-radius:6px;font-size:9px;font-weight:800;padding:2px 6px}
.heart{position:absolute;top:4px;right:6px;color:#ff4d6d;font-size:16px;text-shadow:0 0 6px #000}
#end{text-align:center;color:var(--dim);font-size:13px;padding:26px 0}
#top{position:fixed;right:16px;bottom:20px;width:46px;height:46px;border-radius:50%;padding:0;font-size:20px;display:none;z-index:6}
#toast{position:fixed;left:50%;bottom:24px;transform:translate(-50%,90px);background:linear-gradient(90deg,var(--a),var(--b));color:var(--on);font-weight:700;padding:12px 20px;border-radius:30px;transition:.3s;z-index:9;max-width:92vw;text-align:center}
#toast.show{transform:translate(-50%,0)}
dialog{margin:auto;width:min(440px,94vw);background:var(--card);color:var(--text);border:1px solid var(--line);border-radius:22px;padding:20px;text-align:center}
dialog::backdrop{background:#000c;backdrop-filter:blur(5px)}
dialog img{width:100%;max-height:300px;object-fit:contain;margin-bottom:12px;background:var(--img);border-radius:14px}
dialog h2{font-size:19px}
dialog p{color:var(--dim);margin:8px 0;font-size:13px;overflow-wrap:anywhere}
.meta{display:flex;gap:6px;justify-content:center;flex-wrap:wrap;margin:10px 0}
.meta span{background:var(--glass);border-radius:8px;padding:4px 9px;font-size:11px;color:var(--dim)}
dialog .row{display:flex;gap:8px;justify-content:center;flex-wrap:wrap;margin-top:14px}
dialog .row button{padding:9px 14px;font-size:14px}
footer{text-align:center;color:var(--dim);font-size:11px;margin-top:20px}
.themes{display:flex;gap:10px;justify-content:center;align-items:center;margin:12px 0 2px;flex-wrap:wrap}
.sw{width:30px;height:30px;border-radius:50%;padding:0;border:2px solid transparent;outline:2px solid transparent;outline-offset:2px;transition:.25s}
.sw:hover{transform:scale(1.15)}
.sw.on{outline-color:var(--text)}
#auto{padding:6px 14px;font-size:12px;border-radius:30px}
#auto.on{background:var(--a);color:var(--on);border-color:var(--a)}
.item,.pill,input,select,button,dialog,.bar{transition:background .5s,border-color .5s,color .5s,transform .18s,box-shadow .18s}
::view-transition-old(root),::view-transition-new(root){animation:none;mix-blend-mode:normal}
::view-transition-new(root){z-index:2}
[data-theme=ocean]{--bg:#05101a;--card:#0e1c2b;--card2:#12263a;--line:#1d3a55;--text:#e8f4ff;--dim:#7fa0bd;--a:#2ec5ff;--b:#3b6bff;--on:#021018;--g1:#0b6aa766;--g2:#00d4c844;--barbg:#05101af0}
[data-theme=neon]{--bg:#0a0614;--card:#150d24;--card2:#1d1233;--line:#3a1f63;--text:#fdeaff;--dim:#a58bc4;--a:#ff2bd6;--b:#00e5ff;--on:#12041a;--g1:#ff2bd655;--g2:#00e5ff44;--barbg:#0a0614f0}
[data-theme=forest]{--bg:#060d09;--card:#0f1b14;--card2:#14281c;--line:#21402e;--text:#eafff1;--dim:#82a891;--a:#5dff8f;--b:#1fb86b;--on:#05140a;--g1:#12633a77;--g2:#b6ff3b33;--barbg:#060d09f0}
[data-theme=royal]{--bg:#0b0814;--card:#17122a;--card2:#1e1738;--line:#342a5c;--text:#f3eeff;--dim:#9a8fc0;--a:#ffd166;--b:#a855f7;--on:#1a1000;--g1:#6d28d977;--g2:#ffd16633;--barbg:#0b0814f0}
[data-theme=snow]{--bg:#f2f4fa;--card:#ffffff;--card2:#eef1f9;--line:#d5dae8;--text:#161a2b;--dim:#667090;--a:#ff7a00;--b:#ff2e63;--on:#ffffff;--g1:#ffb02055;--g2:#5b8cff33;--glass:#0000000a;--barbg:#f2f4faf0;--img:#0000000d}
</style></head><body><div class="wrap">
<header><h1>NIROB FF LIBRARY</h1><div class="sub">Free Fire items, icons, banners and avatars</div>
<div class="pills"><span class="pill"><b id="pt">0</b> items</span><span class="pill"><b id="pn">0</b> new</span>
<span class="pill"><span class="dot"></span>Auto check <b>on</b> · <span id="pc">...</span></span></div><div class="themes" id="themes"></div></header>
<div class="bar"><div class="search"><input id="q" type="search" placeholder="Search name, icon or item ID"><button id="clr">&times;</button></div>
<div class="chips" id="chips"></div></div>
<div class="tools"><span class="count" id="count"></span>
<select id="sort"><option value="new">Newest first</option><option value="old">Oldest first</option><option value="az">Name A-Z</option><option value="rare">Rarity</option></select>
<select id="rare"><option value="">All rarity</option></select>
<div class="seg" id="size"><button data-s="s">S</button><button data-s="m">M</button><button data-s="l">L</button></div>
<label class="chk"><input type="checkbox" id="hide">Hide placeholders</label>
<div class="btns"><button id="chk">Check now</button><button class="main" id="zip">Download ZIP</button></div></div>
<div id="grid"></div><div id="end"></div>
<footer>Fan-made library. Game assets belong to Garena. Item data: 0xMe/ItemID2.</footer></div>
<button id="top" title="Back to top">&uarr;</button><div id="toast"></div>
<dialog id="box"><img id="bimg" alt=""><h2 id="bname"></h2><p id="babout"></p><div class="meta" id="bmeta"></div>
<div class="row"><button id="fav">&#9825; Favorite</button><button id="copy">Copy ID</button><button class="main" id="save">Download</button><button id="close">Close</button></div></dialog>
<script>
const $=id=>document.getElementById(id);
const store={get(k,d){try{const v=JSON.parse(localStorage.getItem(k));return v==null?d:v}catch(e){return d}},set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}};
const colors={WHITE:'#9aa0b4',GREEN:'#3ecf6e',BLUE:'#2f9bff',PURPLE:'#a855f7',PURPLE_PLUS:'#e040fb',ORANGE:'#ff9f1c',ORANGE_PLUS:'#ff7a00',RED:'#ff3b3b'};
const prefs=Object.assign({size:'m',sort:'new',hide:true,rare:''},store.get('prefs',{}));
let favs=new Set(store.get('favs',[]));
let cat='all',page=0,total=0,ticket=0,current,stamp=0,loading=false,more=false;
const els=new Map();
const savePrefs=()=>store.set('prefs',prefs);
Object.keys(colors).forEach(r=>$('rare').add(new Option(r.replace('_PLUS','+').toLowerCase(),r)));
$('sort').value=prefs.sort;$('rare').value=prefs.rare;$('hide').checked=prefs.hide;
function setSize(){const m={s:86,m:110,l:150}[prefs.size]||110;document.documentElement.style.setProperty('--min',m+'px');
 [...$('size').children].forEach(b=>b.className=b.dataset.s==prefs.size?'on':'')}
setSize();
CATS.forEach(([k,label])=>{const b=document.createElement('button');b.textContent=label;b.className=k==cat?'on':'';
 b.onclick=()=>{cat=k;[...$('chips').children].forEach(x=>x.className=x==b?'on':'');load(true)};$('chips').append(b)});
function params(withPage){const p=new URLSearchParams({cat,q:$('q').value,rare:prefs.rare,sort:prefs.sort,hide:prefs.hide?1:0});
 if(cat=='favorites')p.set('ids',[...favs].join(','));if(withPage)p.set('page',page);return p}
function setImg(img,list){let n=0;img.onerror=()=>{if(++n<list.length)img.src=list[n];else{img.onerror=null;img.removeAttribute('src')}};img.src=list[0]}
function card(x){
 const el=document.createElement('div');el.className='item';el.style.setProperty('--c',colors[x.rare]||'#555');
 const img=document.createElement('img');img.loading='lazy';img.alt=x.name;setImg(img,x.img);
 const p=document.createElement('p');p.textContent=x.name;el.append(img,p);
 if(x.new){const t=document.createElement('span');t.className='tag';t.textContent='NEW';el.append(t)}
 if(favs.has(x.id)){const h=document.createElement('span');h.className='heart';h.textContent='\u2665';el.append(h)}
 el.onclick=()=>open_(x);els.set(x.id,el);return el}
async function load(reset){
 const mine=++ticket;loading=true;
 if(reset){page=0;more=false;$('grid').textContent='';els.clear();$('end').textContent='Loading...'}
 let d;try{d=await(await fetch('/api/items?'+params(true))).json()}catch(e){$('count').textContent='Server not reachable';loading=false;return}
 if(mine!=ticket)return;
 $('grid').className=cat=='banners'?'wide':'';
 total=d.total;$('count').textContent=total.toLocaleString()+' items';
 d.items.forEach(x=>$('grid').append(card(x)));
 more=(page+1)*d.size<total;loading=false;
 $('end').textContent=more?'Loading more...':total?'End of list':(cat=='favorites'?'No favorites yet. Open an item and tap Favorite.':'Nothing found');
 checkMore()}
function checkMore(){if(more&&!loading&&$('end').getBoundingClientRect().top<innerHeight+500){page++;load()}}
addEventListener('scroll',()=>{checkMore();$('top').style.display=scrollY>800?'block':'none'},{passive:true});
$('top').onclick=()=>scrollTo({top:0});
function open_(x){current=x;setImg($('bimg'),x.img);$('bname').textContent=x.name;$('babout').textContent=x.about;
 $('bmeta').textContent='';[`ID ${x.id}`,x.rare.replace('_PLUS','+'),x.type,x.icon].filter(Boolean).forEach(t=>{const s=document.createElement('span');s.textContent=t;$('bmeta').append(s)});
 $('copy').textContent='Copy ID';favBtn();$('box').showModal()}
function favBtn(){$('fav').textContent=favs.has(current.id)?'\u2665 Favorited':'\u2661 Favorite'}
$('fav').onclick=()=>{const id=current.id,el=els.get(id);
 if(favs.has(id)){favs.delete(id);if(el){const h=el.querySelector('.heart');if(h)h.remove();if(cat=='favorites'){el.remove();$('box').close()}}}
 else{favs.add(id);if(el&&!el.querySelector('.heart')){const h=document.createElement('span');h.className='heart';h.textContent='\u2665';el.append(h)}}
 store.set('favs',[...favs]);favBtn()};
$('close').onclick=()=>$('box').close();
$('box').addEventListener('click',e=>{if(e.target==$('box'))$('box').close()});
$('copy').onclick=()=>navigator.clipboard.writeText(current.id).then(()=>$('copy').textContent='Copied');
$('save').onclick=()=>location.href='/image?id='+current.id;
let timer;$('q').oninput=()=>{$('clr').style.display=$('q').value?'block':'none';clearTimeout(timer);timer=setTimeout(()=>load(true),300)};
$('clr').onclick=()=>{$('q').value='';$('clr').style.display='none';load(true)};
$('sort').onchange=()=>{prefs.sort=$('sort').value;savePrefs();load(true)};
$('rare').onchange=()=>{prefs.rare=$('rare').value;savePrefs();load(true)};
$('hide').onchange=()=>{prefs.hide=$('hide').checked;savePrefs();load(true)};
$('size').onclick=e=>{const s=e.target.dataset&&e.target.dataset.s;if(s){prefs.size=s;savePrefs();setSize()}};
$('zip').onclick=()=>{if(!total)return;
 if(total>LIMIT&&!confirm(`ZIP takes the first ${LIMIT} of ${total}. Continue?`))return;
 location.href='/zip?'+params(false)};
function toast(t){$('toast').textContent=t;$('toast').className='show';setTimeout(()=>$('toast').className='',4500)}
function apply(s,manual){
 $('pt').textContent=(s.total||0).toLocaleString();$('pn').textContent=s.new||0;
 $('pc').textContent=s.checked?new Date(s.checked*1000).toLocaleTimeString():(s.error||'first download...');
 if(s.total&&s.updated!=stamp){const first=!stamp;stamp=s.updated;load(true);
  if(!first&&s.added)toast(s.added+' new items added!')}
 else if(manual)toast(s.error||'No new items. Library is up to date.')}
async function status(path,manual){
 try{const s=await(await fetch(path||'/api/status')).json();apply(s,manual);
  if(!path)setTimeout(status,s.total?30000:3000)}catch(e){if(!path)setTimeout(status,5000)}}
$('chk').onclick=async()=>{$('chk').disabled=true;$('chk').textContent='Checking...';
 await status('/api/check',true);$('chk').disabled=false;$('chk').textContent='Check now'};
const THEMES=[['fire','Fire','#ffb020','#ff4d2e'],['ocean','Ocean','#2ec5ff','#3b6bff'],['neon','Neon','#ff2bd6','#00e5ff'],['forest','Forest','#5dff8f','#1fb86b'],['royal','Royal','#ffd166','#a855f7'],['snow','Snow','#ff7a00','#ff2e63']];
let theme=store.get('theme','fire'),auto=store.get('auto',false),autoTimer;
function paintTheme(t){document.documentElement.dataset.theme=t;
 [...$('themes').querySelectorAll('.sw')].forEach(b=>b.className='sw'+(b.dataset.t==t?' on':''))}
function setTheme(t,x,y){theme=t;store.set('theme',t);
 const run=()=>paintTheme(t);
 if(!document.startViewTransition||matchMedia('(prefers-reduced-motion:reduce)').matches){run();return}
 const tr=document.startViewTransition(run);
 tr.ready.then(()=>{const r=Math.hypot(Math.max(x,innerWidth-x),Math.max(y,innerHeight-y));
  document.documentElement.animate({clipPath:[`circle(0px at ${x}px ${y}px)`,`circle(${r}px at ${x}px ${y}px)`]},
   {duration:800,easing:'ease-in-out',pseudoElement:'::view-transition-new(root)'})}).catch(()=>{})}
function setAuto(on){auto=on;store.set('auto',on);$('auto').className=on?'on':'';clearInterval(autoTimer);
 if(on)autoTimer=setInterval(()=>{const i=THEMES.findIndex(x=>x[0]==theme);setTheme(THEMES[(i+1)%THEMES.length][0],innerWidth/2,120)},12000)}
THEMES.forEach(([k,label,a,b])=>{const e=document.createElement('button');e.className='sw';e.dataset.t=k;e.title=label;
 e.style.background=`linear-gradient(135deg,${a},${b})`;
 e.onclick=ev=>{setAuto(false);const r=e.getBoundingClientRect();setTheme(k,ev.clientX||r.left+15,ev.clientY||r.top+15)};$('themes').append(e)});
const ab=document.createElement('button');ab.id='auto';ab.textContent='Auto change';ab.onclick=()=>setAuto(!auto);$('themes').append(ab);
paintTheme(theme);setAuto(auto);
status();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    def send(self, body, ctype, filename=None, code=200, cache=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Access-Control-Allow-Origin", "*")
        if cache:
            self.send_header("Cache-Control", cache)
        if ctype.startswith(("text/", "application/json")) and \
                "gzip" in self.headers.get("Accept-Encoding", ""):
            body = gzip.compress(body)
            self.send_header("Content-Encoding", "gzip")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, code=200):
        self.send(json.dumps(obj).encode(), "application/json", code=code)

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
            head = (f"<script>const CATS={json.dumps([[k, v[0]] for k, v in CATS.items()])},"
                    f"LIMIT={ZIP_LIMIT};</script>")
            page = PAGE.replace("<script>", head + "<script>", 1)
            self.send(page.encode(), "text/html; charset=utf-8")
        elif route == "/api/status":
            self.json({"total": len(state["items"]), "updated": state["updated"],
                       "checked": state["checked"], "error": state["error"],
                       "added": state["added"], "new": len(state["new"])})
        elif route == "/api/check":
            if time.time() - state["checked"] > 20:
                update()
            self.json({"total": len(state["items"]), "updated": state["updated"],
                       "checked": state["checked"], "error": state["error"],
                       "added": state["added"], "new": len(state["new"])})
        elif route == "/api/items":
            found = search(q)
            n = q.get("page", ["0"])[0]
            start = (int(n) if n.isdigit() else 0) * PAGE_SIZE
            self.json({"total": len(found), "size": PAGE_SIZE,
                       "items": [public(x) for x in found[start:start + PAGE_SIZE]]})
        elif route == "/api/cats":
            self.json(cat_counts())
        elif route.startswith(("/api/img", "/api/image", "/api/item/")):
            self.api_item(route, q)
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

    def api_item(self, route, q):
        """/api/img/{id}.png  /api/img?id=  /api/item/{id}"""
        tail = route.rsplit("/", 1)[-1]
        item_id = (q.get("id", [""])[0] or tail).removesuffix(".png")
        if not (item_id.isdigit() and len(item_id) <= 12):
            return self.json({"error": "Use a numeric item ID, like /api/img/100000001.png"}, 400)
        if route.startswith("/api/item/"):
            item = state["index"].get(item_id)
            if not item:
                return self.json({"error": "Item not found"}, 404)
            return self.json(public(item))
        data = item_image(item_id)
        if data:
            kind = "image/webp" if data[8:12] == b"WEBP" else "image/png"
            self.send(data, kind, cache="public, max-age=86400, s-maxage=604800")
        else:
            self.json({"error": "No image for this ID"}, 404)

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
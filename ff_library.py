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
# Item lists, tried in order. If the first is down, the next one is used.
DATA_URLS = [
    GH + "0xMe/ItemID2/main/assets/data/itemData.json",
    GH + "jinix6/ItemID/main/assets/data/itemData.json",
]
BANNERS = GH + "90xExe/FreeFireAllIconBy90x/main/BANNERS/"
# Item images by ID, tried in order ({} is the item ID).
ID_SOURCES = [
    GH + "ShahGCreator/icon/main/PNG/{}.png",
    GH + "KingofGames02/Free-Fire-Items-Library/main/ff-icons/{}.png",
    GH + "I-SHOW-AKIRU200/AKIRU-ICONS/main/ICONS/{}.png",
    GH + "Shahilali5/FFICONS/main/PNG/{}.png",
    GH + "xkufa/itemsxkufa/main/PNG/{}.png",
    GH + "AfnanTawsif/ff-catalog/main/Item-icons/{}.webp",
]
# Item images by icon name.
PNGS = GH + "0xme/ff-resources/refs/heads/main/pngs/300x300/"
# Last resort mirrors.
CDN_SOURCES = [
    "https://cdn.jsdelivr.net/gh/ShahGCreator/icon@main/PNG/{}.png",
    "https://cdn.jsdelivr.net/gh/Shahilali5/FFICONS@main/PNG/{}.png",
    "https://cdn.jsdelivr.net/gh/xkufa/itemsxkufa@main/PNG/{}.png",
]

HOST = os.environ.get("HOST", "0.0.0.0" if "PORT" in os.environ else "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
UPDATE_EVERY = 600           # auto check every 10 minutes
PAGE_SIZE = 60
SERVERLESS = bool(os.environ.get("VERCEL"))
ZIP_LIMIT = int(os.environ.get("ZIP_LIMIT", "100" if SERVERLESS else "0"))  # 0 = no limit (Vercel allows only 4.5 MB replies)
CACHE = "/tmp/ff_cache" if SERVERLESS else os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "ff_cache")

# key: (label, {"coll": collectionType values, "type": itemType values})
CATS = {
    "all": ("All", None),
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
zip_lock = threading.BoundedSemaphore(2)   # at most 2 big ZIPs at once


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
    state["error"] = ""
    for url in DATA_URLS:
        headers = {}
        if state["items"] and meta.get("etag") and meta.get("src") == url:
            headers["If-None-Match"] = meta["etag"]
        try:
            raw, h = get(url, headers)
            items = [x for x in json.loads(raw) if str(x.get("itemID", "")).isdigit()]
            if not items:
                raise ValueError("empty item list")
            if state["items"] and len(items) < len(state["items"]) * 0.9:
                raise ValueError("list looks incomplete")
            old = {x["itemID"] for x in state["items"]}
            added = {x["itemID"] for x in items} - old if old else set()
            state["added"] = len(added)
            if added:
                state["new"] = added
            write_file("items.json", raw)
            use(items)
            state["updated"] = int(time.time())
            write_file("meta.json", json.dumps({
                "etag": h.get("ETag"), "src": url, "updated": state["updated"],
                "new": sorted(state["new"])}).encode())
            print(f"Updated from {url}: {len(items)} items, {len(added)} new")
            state["error"] = ""
            break
        except urllib.error.HTTPError as e:
            if e.code == 304:
                state["error"] = ""
                break
            state["error"] = f"Update failed: {e}"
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
        out = {"all": len(state["items"])}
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
    urls += [u.format(i) for u in ID_SOURCES]
    if icon and icon != "unname":
        urls.append(PNGS + quote(icon) + ".png")
    urls += [u.format(i) for u in CDN_SOURCES]
    return urls


def public(x):
    return {"id": x["itemID"], "name": x.get("description") or x.get("icon", ""),
            "about": x.get("description2", ""), "icon": x.get("icon", ""),
            "rare": x.get("Rare", "NONE"), "type": x.get("itemType", ""),
            "coll": x.get("collectionType", ""), "new": x["itemID"] in state["new"],
            "img": image_urls(x)[:3]}


def fetch_image(x):
    for url in image_urls(x):
        try:
            data = get(url)[0]
            ext = "webp" if data[8:12] == b"WEBP" else "png"
            return f'{x["itemID"]}.{ext}', data
        except Exception:
            pass
    return None


PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#0f0f0f">
<title>Free Fire Item Library</title><style>
:root{--bg:#0f0f0f;--panel:#171717;--well:#0a0a0a;--line:#2c2c2c;--text:#e8e8e8;--mute:#8c8c8c;--min:128px}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--text);font:14px/1.45 -apple-system,"Segoe UI",Roboto,Helvetica,Arial,sans-serif;min-height:100vh}
.wrap{max-width:1180px;margin:0 auto;padding:22px 16px 60px}
header{display:flex;align-items:baseline;justify-content:space-between;gap:12px;padding-bottom:14px;border-bottom:1px solid var(--line)}
h1{font-size:20px;font-weight:600;letter-spacing:-.01em}
#total{color:var(--mute);font-size:13px;white-space:nowrap}
input,select,button{font:inherit;color:inherit;background:var(--panel);border:1px solid var(--line);border-radius:4px;padding:8px 10px}
button{cursor:pointer}
button:hover,select:hover,input:hover{border-color:#5a5a5a}
input:focus,select:focus,button:focus-visible{outline:1px solid #bbb;outline-offset:1px}
button:disabled{opacity:.5;cursor:default}
.primary{background:var(--text);color:#111;border-color:var(--text)}
.primary:hover{background:#fff;border-color:#fff}
.top{position:sticky;top:0;z-index:5;background:var(--bg);padding-top:14px}
.search{position:relative}
.search input{width:100%;padding:10px 38px 10px 12px}
#clr{position:absolute;right:2px;top:2px;bottom:2px;border:0;background:none;color:var(--mute);font-size:18px;line-height:1;padding:0 12px;display:none}
.tabs{display:flex;flex-wrap:wrap;gap:0 20px;padding:6px 0 0;border-bottom:1px solid var(--line)}
.tab{background:none;border:0;border-bottom:2px solid transparent;border-radius:0;padding:8px 0 7px;color:var(--mute);margin-bottom:-1px}
.tab:hover{color:var(--text);border-color:transparent;border-bottom-color:#555}
.tab.on{color:var(--text);border-bottom-color:var(--text)}
.tools{display:flex;flex-wrap:wrap;gap:8px 10px;align-items:center;margin:14px 0}
.tools .count{color:var(--mute);margin-right:auto}
.tools select,.tools button{padding:6px 9px;font-size:13px}
.chk{display:flex;align-items:center;gap:6px;color:var(--mute);font-size:13px;cursor:pointer}
.chk input{width:14px;height:14px;padding:0;accent-color:#ddd}
#grid{display:grid;gap:10px;grid-template-columns:repeat(auto-fill,minmax(var(--min),1fr))}
#grid.wide{grid-template-columns:repeat(auto-fill,minmax(calc(var(--min)*1.9),1fr))}
.item{position:relative;background:var(--panel);border:1px solid var(--line);border-radius:4px;padding:6px 6px 8px;cursor:pointer}
.item:hover{border-color:#6a6a6a}
.item img{width:100%;aspect-ratio:1;object-fit:contain;display:block;background:var(--well)}
.wide .item img{aspect-ratio:11/3}
.item p{font-size:12px;color:var(--mute);white-space:nowrap;overflow:hidden;text-overflow:ellipsis;margin-top:7px}
.item:hover p{color:var(--text)}
.star{position:absolute;top:9px;right:11px;font-size:13px;color:#fff;text-shadow:0 0 3px #000}
#end{color:var(--mute);font-size:13px;padding:26px 0;text-align:center}
#top{position:fixed;right:14px;bottom:16px;display:none;padding:7px 11px}
#toast{position:fixed;left:16px;bottom:16px;background:var(--text);color:#111;padding:10px 14px;border-radius:4px;font-size:13px;opacity:0;pointer-events:none;transition:opacity .2s;z-index:20;max-width:calc(100vw - 32px)}
#toast.show{opacity:1}
dialog{margin:auto;width:min(420px,94vw);max-height:92vh;overflow-y:auto;background:var(--bg);color:var(--text);border:1px solid #444;border-radius:6px;padding:16px}
dialog::backdrop{background:#000b}
dialog img{width:100%;max-height:300px;object-fit:contain;background:var(--well);display:block}
dialog h2{font-size:16px;font-weight:600;margin-top:12px}
dialog p{color:var(--mute);margin-top:6px;font-size:13px;overflow-wrap:anywhere}
dl{display:grid;grid-template-columns:auto 1fr;gap:4px 14px;margin:12px 0;font-size:13px}
dt{color:var(--mute)}dd{overflow-wrap:anywhere}
dialog .row{display:flex;gap:8px;flex-wrap:wrap;margin-top:14px}
dialog .row button{padding:7px 12px;font-size:13px}
dialog .row .gap{margin-left:auto}
footer{color:var(--mute);font-size:12px;margin-top:30px;padding-top:14px;border-top:1px solid var(--line);line-height:1.7}
footer code{font:12px ui-monospace,Consolas,monospace;color:var(--text)}
@media(max-width:700px){
 .wrap{padding:16px 12px 50px}
 .tabs{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}
 .tab{white-space:nowrap}
 .tools .count{width:100%}
}
</style></head><body><div class="wrap">
<header><h1>Free Fire Item Library</h1><span id="total"></span></header>
<div class="top"><div class="search"><input id="q" type="search" placeholder="Search by name, icon or item ID" autocomplete="off"><button id="clr" aria-label="Clear">&times;</button></div>
<nav class="tabs" id="tabs"></nav></div>
<div class="tools"><span class="count" id="count"></span>
<select id="sort"><option value="new">Newest first</option><option value="old">Oldest first</option><option value="az">Name A-Z</option><option value="rare">Rarity</option></select>
<select id="rare"><option value="">All rarity</option></select>
<select id="size"><option value="s">Small</option><option value="m">Medium</option><option value="l">Large</option></select>
<label class="chk"><input type="checkbox" id="hide">Hide placeholders</label>
<button id="chk">Check for updates</button><button class="primary" id="zip">Download ZIP</button></div>
<div id="grid"></div><div id="end"></div>
<footer>Fan-made, not affiliated with Garena. Game images belong to Garena.<br>
Item data: 0xMe/ItemID2. Icons: ShahGCreator, KingofGames02, I-SHOW-AKIRU200, Shahilali5, xkufa, AfnanTawsif, 90xExe.<br>
Image by ID: <code>/api/img/{id}.png</code></footer></div>
<button id="top">Top</button><div id="toast"></div>
<dialog id="box"><img id="bimg" alt=""><h2 id="bname"></h2><p id="babout"></p><dl id="bmeta"></dl>
<div class="row"><button id="fav">Favorite</button><button id="copy">Copy ID</button><button id="copyurl">Copy image link</button></div>
<div class="row"><button class="primary" id="save">Download</button><button class="gap" id="close">Close</button></div></dialog>
<script>
const $=id=>document.getElementById(id);
const store={get(k,d){try{const v=JSON.parse(localStorage.getItem(k));return v==null?d:v}catch(e){return d}},set(k,v){try{localStorage.setItem(k,JSON.stringify(v))}catch(e){}}};
const RARITY=['WHITE','GREEN','BLUE','PURPLE','PURPLE_PLUS','ORANGE','ORANGE_PLUS','RED'];
const prefs=Object.assign({size:'m',sort:'new',hide:false,rare:''},store.get('prefs2',{}));
let favs=new Set(store.get('favs',[]));
let cat='all',page=0,total=0,ticket=0,current,stamp=0,loading=false,more=false;
const els=new Map();
const imgUrl=id=>`${location.origin}/api/img/${id}.png`;
const save=()=>store.set('prefs2',prefs);
function toast(t){const e=$('toast');e.textContent=t;e.className='show';clearTimeout(toast.t);toast.t=setTimeout(()=>e.className='',3500)}
function copy(t,msg){navigator.clipboard.writeText(t).then(()=>toast(msg),()=>toast('Copy failed'))}
RARITY.forEach(r=>$('rare').add(new Option(r.replace('_PLUS','+').toLowerCase().replace(/^./,c=>c.toUpperCase()),r)));
$('sort').value=prefs.sort;$('rare').value=prefs.rare;$('hide').checked=prefs.hide;$('size').value=prefs.size;
function setSize(){document.documentElement.style.setProperty('--min',({s:104,m:128,l:170})[prefs.size]+'px')}
setSize();
CATS.forEach(([k,label])=>{const b=document.createElement('button');b.className='tab'+(k==cat?' on':'');b.textContent=label;
 b.onclick=()=>{cat=k;[...$('tabs').children].forEach(x=>x.classList.toggle('on',x==b));load(true)};$('tabs').append(b)});
function params(withPage){const p=new URLSearchParams({cat,q:$('q').value,rare:prefs.rare,sort:prefs.sort,hide:prefs.hide?1:0});
 if(cat=='favorites')p.set('ids',[...favs].join(','));if(withPage)p.set('page',page);return p}
function setImg(img,list){let n=0;img.onerror=()=>{if(++n<list.length)img.src=list[n];else{img.onerror=null;img.removeAttribute('src')}};img.src=list[0]}
const srcs=x=>[...x.img,'/api/img/'+x.id+'.png'];
function star(el){if(!el.querySelector('.star')){const s=document.createElement('span');s.className='star';s.textContent='\u2605';el.append(s)}}
function card(x){
 const el=document.createElement('div');el.className='item';
 const img=document.createElement('img');img.loading='lazy';img.alt=x.name;setImg(img,srcs(x));
 const p=document.createElement('p');p.textContent=x.name;p.title=x.name;el.append(img,p);
 if(favs.has(x.id))star(el);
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
 $('end').textContent=more?'':total?'End of list':(cat=='favorites'?'No favorites yet. Open an item and choose Favorite.':'Nothing found');
 checkMore()}
function checkMore(){if(more&&!loading&&$('end').getBoundingClientRect().top<innerHeight+500){page++;load()}}
addEventListener('scroll',()=>{checkMore();$('top').style.display=scrollY>800?'block':'none'},{passive:true});
$('top').onclick=()=>scrollTo({top:0});
function open_(x){current=x;setImg($('bimg'),srcs(x));$('bname').textContent=x.name;$('babout').textContent=x.about;
 const m=$('bmeta');m.textContent='';
 [['ID',x.id],['Rarity',x.rare.replace('_PLUS','+').toLowerCase()],['Type',x.type],['Icon',x.icon]].forEach(([k,v])=>{if(!v)return;
  const a=document.createElement('dt'),b=document.createElement('dd');a.textContent=k;b.textContent=v;m.append(a,b)});
 favBtn();$('box').showModal()}
function favBtn(){$('fav').textContent=favs.has(current.id)?'Remove favorite':'Favorite'}
$('fav').onclick=()=>{const id=current.id,el=els.get(id);
 if(favs.has(id)){favs.delete(id);if(el){const s=el.querySelector('.star');if(s)s.remove();if(cat=='favorites'){el.remove();$('box').close()}}}
 else{favs.add(id);if(el)star(el)}
 store.set('favs',[...favs]);favBtn()};
$('close').onclick=()=>$('box').close();
$('box').addEventListener('click',e=>{if(e.target==$('box'))$('box').close()});
$('copy').onclick=()=>copy(current.id,'ID copied');
$('copyurl').onclick=()=>copy(imgUrl(current.id),'Image link copied');
$('save').onclick=()=>location.href='/image?id='+current.id;
let timer;$('q').oninput=()=>{$('clr').style.display=$('q').value?'block':'none';clearTimeout(timer);timer=setTimeout(()=>load(true),300)};
$('clr').onclick=()=>{$('q').value='';$('clr').style.display='none';load(true)};
$('sort').onchange=()=>{prefs.sort=$('sort').value;save();load(true)};
$('rare').onchange=()=>{prefs.rare=$('rare').value;save();load(true)};
$('hide').onchange=()=>{prefs.hide=$('hide').checked;save();load(true)};
$('size').onchange=()=>{prefs.size=$('size').value;save();setSize()};
$('zip').onclick=()=>{if(!total)return;
 if(LIMIT&&total>LIMIT){if(!confirm(`The ZIP holds the first ${LIMIT} of ${total} items. Continue?`))return}
 else if(total>1000&&!confirm(`This downloads about ${total.toLocaleString()} images as one ZIP and can take a long time. Keep this page open. Continue?`))return;
 toast("ZIP download started");
 location.href='/zip?'+params(false)};
function apply(s,manual){
 $('total').textContent=s.total?s.total.toLocaleString()+' items':(s.error||'Downloading item list...');
 if(s.total&&s.updated!=stamp){const first=!stamp;stamp=s.updated;load(true);
  if(!first&&s.added)toast(s.added+' items added')}
 else if(manual)toast(s.error||'Already up to date')}
async function status(path,manual){
 try{const s=await(await fetch(path||'/api/status')).json();apply(s,manual);
  if(!path)setTimeout(status,s.total?30000:3000)}catch(e){if(!path)setTimeout(status,5000)}}
$('chk').onclick=async()=>{$('chk').disabled=true;await status('/api/check',true);$('chk').disabled=false};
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
            return self.text("Too many ZIPs are being made right now. Try again soon.", 429)
        try:
            cat = q.get("cat", ["all"])[0]
            cat = cat if cat in CATS else "all"
            items = search(q)
            if ZIP_LIMIT:
                items = items[:ZIP_LIMIT]
                return self.zip_in_memory(items, cat)
            self.zip_stream(items, cat)
        finally:
            zip_lock.release()

    def zip_in_memory(self, items, cat):
        """Small ZIP, sent in one piece (used on Vercel)."""
        buf, count = io.BytesIO(), 0
        with ThreadPoolExecutor(12) as pool, zipfile.ZipFile(buf, "w") as z:
            for got in pool.map(fetch_image, items):
                if got:
                    z.writestr(*got)
                    count += 1
        if not count:
            return self.text("No images found", 404)
        self.send(buf.getvalue(), "application/zip", f"NIROBxBANNERS_{cat}.zip")

    def zip_stream(self, items, cat):
        """Full ZIP, written while images download, so memory stays small."""
        class Out:                       # no tell/seek: zipfile then streams
            def __init__(self, f):
                self.f = f
            def write(self, b):
                self.f.write(b)
                return len(b)
            def flush(self):
                self.f.flush()

        self.send_response(200)
        self.send_header("Content-Type", "application/zip")
        self.send_header("Content-Disposition", f'attachment; filename="NIROBxBANNERS_{cat}.zip"')
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Connection", "close")
        self.end_headers()
        self.close_connection = True
        missing, count = [], 0
        try:
            with ThreadPoolExecutor(16) as pool, zipfile.ZipFile(Out(self.wfile), "w", zipfile.ZIP_STORED) as z:
                for n in range(0, len(items), 64):
                    batch = items[n:n + 64]
                    for x, got in zip(batch, pool.map(fetch_image, batch)):
                        if got:
                            info = zipfile.ZipInfo(got[0], time.localtime()[:6])
                            info.compress_type = zipfile.ZIP_STORED
                            z.writestr(info, got[1])
                            count += 1
                        else:
                            missing.append(x["itemID"])
                if missing:
                    z.writestr("missing_ids.txt", "No image found for these item IDs:\n" + "\n".join(missing))
            print(f"ZIP {cat}: {count} images, {len(missing)} missing")
        except (BrokenPipeError, ConnectionResetError):
            print("ZIP cancelled by the browser")

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    load_cache()
    threading.Thread(target=updater, daemon=True).start()
    print(f"Open http://127.0.0.1:{PORT} in your browser (Ctrl+C to stop)")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()

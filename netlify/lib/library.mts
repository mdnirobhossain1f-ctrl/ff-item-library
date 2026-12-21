// Shared item-library logic for the Netlify Functions (a port of ff_library.py).
// The item list and its check state are kept in Netlify Blobs so every function
// instance sees the same data and "new item" tracking survives between requests.
import { getStore } from '@netlify/blobs'

const GH = 'https://raw.githubusercontent.com/'
const DATA_URL = GH + '0xMe/ItemID2/main/assets/data/itemData.json'
const BANNERS = GH + '90xExe/FreeFireAllIconBy90x/main/BANNERS/'
const ICONS = GH + 'ShahGCreator/icon/main/PNG/'
const CDN = 'https://cdn.jsdelivr.net/gh/ShahGCreator/icon@main/PNG/'
const PNGS = GH + '0xme/ff-resources/refs/heads/main/pngs/300x300/'

export const UPDATE_EVERY = 600 // seconds between checks (10 minutes)
export const PAGE_SIZE = 60
export const ZIP_LIMIT = 500

type Item = Record<string, any> & { itemID: string }

const CATS: Record<string, [string, string] | null> = {
  all: null,
  new: null,
  avatars: ['collectionType', 'HEADPIC'],
  banners: ['collectionType', 'BANNER'],
  characters: ['itemType', 'AVATAR'],
  clothes: ['itemType', 'CLOTHES'],
  bundles: ['itemType', 'BUNDLE'],
  weapons: ['collectionType', 'WEAPON_SKIN'],
  emotes: ['collectionType', 'EMOTE'],
  pets: ['itemType', 'PET'],
  vehicles: ['collectionType', 'VEHICLE_SKIN'],
  parachutes: ['collectionType', 'PARACHUTE'],
  backpacks: ['collectionType', 'GAMEBAG'],
  crates: ['itemType', 'TREASUREBOX'],
}
const HIDE_IN_ALL = new Set(['DEBRIS', 'TREASUREBOX', 'VIRTUAL', 'OPTIONAL_BUNDLE']) // still searchable

interface Meta {
  etag?: string | null
  updated: number
  checked: number
  error: string
  added: number
  new: string[]
}

const emptyMeta = (): Meta => ({ updated: 0, checked: 0, error: '', added: 0, new: [] })

// Per-instance copy of the stored data, only used to avoid re-reading 9 MB on every request.
const mem: { items: Item[]; newSet: Set<string>; updated: number; meta: Meta } = {
  items: [],
  newSet: new Set(),
  updated: -1,
  meta: emptyMeta(),
}

const store = () => getStore('ff-library')
const now = () => Math.floor(Date.now() / 1000)

function use(items: Item[], meta: Meta) {
  // Generic items that share one placeholder icon (like the red box) go last.
  const counts = new Map<string, number>()
  for (const x of items) counts.set(x.icon, (counts.get(x.icon) || 0) + 1)
  const generic = (x: Item) => ((counts.get(x.icon) || 0) > 20 || x.icon === 'unname' ? 1 : 0)
  items.sort((a, b) => generic(a) - generic(b) || Number(b.itemID) - Number(a.itemID))
  mem.items = items
  mem.updated = meta.updated
}

function parse(raw: string): Item[] {
  const list = JSON.parse(raw)
  return (Array.isArray(list) ? list : [])
    .filter((x) => /^\d+$/.test(String(x?.itemID ?? '')))
    .map((x) => ({ ...x, itemID: String(x.itemID) }))
}

async function saveMeta(meta: Meta) {
  mem.meta = meta
  mem.newSet = new Set(meta.new)
  await store().setJSON('meta', meta)
}

/** Download the item list only if it changed since the last check. */
export async function update() {
  const meta: Meta = { ...emptyMeta(), ...mem.meta }
  const headers: Record<string, string> = { 'User-Agent': 'Mozilla/5.0' }
  if (mem.items.length && meta.etag) headers['If-None-Match'] = meta.etag
  try {
    const res = await fetch(DATA_URL, { headers })
    if (res.status === 304) {
      meta.error = ''
    } else if (!res.ok) {
      throw new Error(`HTTP ${res.status}`)
    } else {
      const raw = await res.text()
      const items = parse(raw)
      if (!items.length) throw new Error('empty item list')
      const old = new Set(mem.items.map((x) => x.itemID))
      const added = old.size ? items.filter((x) => !old.has(x.itemID)).map((x) => x.itemID) : []
      meta.added = added.length
      if (added.length) meta.new = added
      meta.etag = res.headers.get('ETag')
      meta.updated = now()
      meta.error = ''
      await store().set('items', raw)
      use(items, meta)
      console.log(`Updated: ${items.length} items, ${added.length} new`)
    }
  } catch (e) {
    meta.error = `Update failed: ${e instanceof Error ? e.message : e}`
    console.log(meta.error)
  }
  meta.checked = now()
  await saveMeta(meta)
}

/** Load the latest stored state, and check the source when it is due. */
export async function sync({ check = false } = {}) {
  const meta: Meta = { ...emptyMeta(), ...((await store().get('meta', { type: 'json' })) || {}) }
  mem.meta = meta
  mem.newSet = new Set(meta.new)
  if (meta.updated !== mem.updated || !mem.items.length) {
    const raw = await store().get('items')
    if (raw) {
      try {
        use(parse(raw), meta)
      } catch {
        mem.items = []
      }
    }
  }
  const due = now() - meta.checked > (check ? 20 : UPDATE_EVERY)
  if (!mem.items.length || due) await update()
}

export function status() {
  const m = mem.meta
  return { total: mem.items.length, updated: m.updated, checked: m.checked, error: m.error, added: m.added }
}

export function search(q: URLSearchParams) {
  const cat = q.get('cat') || 'all'
  const text = (q.get('q') || '').toLowerCase().trim()
  const rare = q.get('rare') || ''
  const rule = CATS[cat]
  return mem.items.filter((x) => {
    if (cat === 'all' && !text && HIDE_IN_ALL.has(x.itemType)) return false
    if (cat === 'new' && !mem.newSet.has(x.itemID)) return false
    if (rule && x[rule[0]] !== rule[1]) return false
    if (rare && x.Rare !== rare) return false
    if (text && !`${x.itemID} ${x.description || ''} ${x.icon || ''}`.toLowerCase().includes(text)) return false
    return true
  })
}

export function imageUrls(x: Item) {
  const i = x.itemID
  const icon = x.icon || ''
  const urls = x.collectionType === 'BANNER' ? [BANNERS + `${i}.png`] : []
  urls.push(ICONS + `${i}.png`)
  if (icon && icon !== 'unname') urls.push(PNGS + encodeURIComponent(icon) + '.png')
  urls.push(CDN + `${i}.png`)
  return urls
}

export function publicItem(x: Item) {
  return {
    id: x.itemID,
    name: x.description || x.icon || '',
    about: x.description2 || '',
    icon: x.icon || '',
    rare: x.Rare || 'NONE',
    type: x.itemType || '',
    coll: x.collectionType || '',
    new: mem.newSet.has(x.itemID),
    img: imageUrls(x),
  }
}

export function findItem(id: string) {
  return mem.items.find((x) => x.itemID === id)
}

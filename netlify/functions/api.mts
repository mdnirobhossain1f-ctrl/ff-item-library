import type { Config } from '@netlify/functions'
import { PAGE_SIZE, ZIP_LIMIT, findItem, imageUrls, publicItem, search, status, sync } from '../lib/library.mts'

const noStore = { 'Cache-Control': 'no-store' }

export default async (req: Request) => {
  const url = new URL(req.url)
  const q = url.searchParams

  switch (url.pathname) {
    case '/api/status':
      await sync()
      return Response.json(status(), { headers: noStore })

    case '/api/check':
      await sync({ check: true })
      return Response.json(status(), { headers: noStore })

    case '/api/items': {
      await sync()
      const found = search(q)
      if (q.get('zip')) {
        // List for the in-browser ZIP download (newest ZIP_LIMIT matches).
        return Response.json(
          { total: found.length, items: found.slice(0, ZIP_LIMIT).map(publicItem) },
          { headers: noStore },
        )
      }
      const n = q.get('page') || '0'
      const start = (/^\d+$/.test(n) ? Number(n) : 0) * PAGE_SIZE
      return Response.json(
        { total: found.length, size: PAGE_SIZE, items: found.slice(start, start + PAGE_SIZE).map(publicItem) },
        { headers: noStore },
      )
    }

    case '/image': {
      await sync()
      const item = findItem(q.get('id') || '')
      if (item) {
        for (const src of imageUrls(item)) {
          try {
            const res = await fetch(src, { headers: { 'User-Agent': 'Mozilla/5.0' } })
            if (res.ok) {
              return new Response(await res.arrayBuffer(), {
                headers: {
                  'Content-Type': 'image/png',
                  'Content-Disposition': `attachment; filename="${item.itemID}.png"`,
                  'Cache-Control': 'public, max-age=3600',
                },
              })
            }
          } catch {
            // try the next image source
          }
        }
      }
      return new Response('No image for this item', { status: 404, headers: { 'Content-Type': 'text/plain; charset=utf-8' } })
    }
  }
  return new Response('Not found', { status: 404 })
}

export const config: Config = {
  path: ['/api/status', '/api/check', '/api/items', '/image'],
}

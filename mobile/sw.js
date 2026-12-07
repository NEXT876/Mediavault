// Streams large videos: the player's range requests are answered piece by piece with bytes the page
// downloads from MEGA, so a whole video never sits in memory (iOS kills the page at a few hundred MB).
// Every other request goes to the network untouched.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', e => e.waitUntil(self.clients.claim()))

self.addEventListener('fetch', e => {
  const m = new URL(e.request.url).pathname.match(/\/stream\/([^/]+)\//)
  if (m) e.respondWith(serve(e, decodeURIComponent(m[1])))
})

async function serve(e, id) {
  const range = e.request.headers.get('range') || 'bytes=0-'
  const own = e.clientId && await self.clients.get(e.clientId)
  // a media request may carry no clientId: then ask every window, one of them shows the video
  for (const client of own ? [own] : await self.clients.matchAll({ type: 'window' })) {
    const r = await ask(client, { kind: 'range', id, range })
    if (r.error) continue
    if (r.invalid) return new Response(null, { status: 416, headers: { 'Content-Range': `bytes */${r.size}` } })
    const fullEnd = r.fullEnd ?? r.end
    const headers = {
      'Content-Type': r.type,
      'Content-Length': String(fullEnd - r.start + 1),
      'Content-Range': `bytes ${r.start}-${fullEnd}/${r.size}`,
      'Accept-Ranges': 'bytes',
    }
    if (r.end >= fullEnd) return new Response(r.bytes, { status: 206, headers })
    // Stream the full requested range inside one continuous 206 response so AVFoundation
    // does not stall at truncated-response boundaries while pulling from the page's cache.
    let pos = r.end + 1
    let cancelled = false
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(r.bytes)
        if (pos > fullEnd) controller.close()
      },
      async pull(controller) {
        if (cancelled || pos > fullEnd) {
          if (!cancelled) controller.close()
          return
        }
        const next = await ask(client, { kind: 'range', id, range: `bytes=${pos}-${fullEnd}` })
        if (cancelled) return
        if (next.error || next.invalid || !next.bytes?.byteLength) {
          controller.error(new Error(next.error || 'stream interrupted'))
          return
        }
        pos = next.end + 1
        controller.enqueue(next.bytes)
        if (pos > fullEnd) controller.close()
      },
      cancel() { cancelled = true },
    })
    return new Response(stream, { status: 206, headers })
  }
  return new Response(null, { status: 404 })
}

const ASK_TIMEOUT = 20000

function ask(client, msg) {
  return new Promise(resolve => {
    const ch = new MessageChannel()
    let settled = false
    const finish = data => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      ch.port1.onmessage = null
      ch.port1.onmessageerror = null
      try { ch.port1.close() } catch {}
      resolve(data)
    }
    const timer = setTimeout(() => finish({ error: 'timeout' }), ASK_TIMEOUT)
    ch.port1.onmessage = ({ data }) => finish(data ?? { error: 'empty response' })
    ch.port1.onmessageerror = () => finish({ error: 'messageerror' })
    try {
      client.postMessage(msg, [ch.port2])
    } catch {
      finish({ error: 'postMessage failed' })
    }
  })
}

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
    return new Response(r.bytes, {
      status: 206,
      headers: {
        'Content-Type': r.type,
        'Content-Length': String(r.bytes.byteLength),
        'Content-Range': `bytes ${r.start}-${r.end}/${r.size}`,
        'Accept-Ranges': 'bytes',
      },
    })
  }
  return new Response(null, { status: 404 })
}

function ask(client, msg) {
  return new Promise(resolve => {
    const ch = new MessageChannel()
    ch.port1.onmessage = ({ data }) => resolve(data)
    client.postMessage(msg, [ch.port2])
  })
}

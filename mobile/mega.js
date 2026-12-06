// megajs 1.3.9 is vendored (mobile/vendor): the MEGA session must not depend on code a CDN serves at runtime.
import { Storage } from './vendor/megajs-1.3.9.mjs'
import { DATA_DIR, contentKey, fingerprint, fingerprintFile, mimeType, videoKey, parseRange, showsAsImage, uniqueName } from './logic.js'

const THUMB_EDGE = 300
let persisted = false
let generation = 0 // bumped by logout(): in-flight cache writes of an older generation are dropped

function persistOnce() {
  if (persisted) return
  persisted = true
  navigator.storage?.persist?.().catch(() => {})
}

export async function login(email, password, code) {
  const storage = await new Storage({ email, password, secondFactorCode: code || undefined }).ready
  localStorage.setItem('mv-session', JSON.stringify({ ...storage.toJSON(), options: { email } }))
  persistOnce()
  return storage
}

export async function restoreSession() {
  const raw = localStorage.getItem('mv-session')
  if (!raw) return null
  try {
    const storage = Storage.fromJSON(JSON.parse(raw))
    await storage.reload(true)
    persistOnce()
    return storage
  } catch (e) {
    // megajs errors are plain Errors with the code in the message; only a dead session is dropped,
    // everything else (offline, EAGAIN, ...) keeps it and lets the UI show the retry screen
    if (/ESID|EACCESS/.test(e?.message)) {
      localStorage.removeItem('mv-session')
      return null
    }
    throw e
  }
}

export const epoch = () => generation // lets callers notice a logout between two steps

export async function logout() {
  generation++
  for (const k of ['mv-session', 'mv-folder', 'mv-sort', 'mv-wheel']) localStorage.removeItem(k)
  for (const k of Object.keys(localStorage)) if (/^mv-(queue|sent):/.test(k)) localStorage.removeItem(k)
  await caches.delete('mv-files')
  await caches.delete('mv-thumbs')
}

async function cacheGet(cacheName, key) {
  const hit = await (await caches.open(cacheName)).match(key)
  return hit ? hit.blob() : null
}

async function cachePut(cacheName, key, blob, gen) {
  if (gen !== generation) return
  try { // caching is only an optimization (iOS may throw QuotaExceededError)
    const cache = await caches.open(cacheName)
    if (gen !== generation) return
    await cache.put(key, new Response(blob, { headers: { 'Content-Type': blob.type } }))
  } catch (e) {
    console.warn('cache write failed', e)
  }
}

// The whole file is held in memory: only for pictures and small videos, larger ones are streamed (streamUrl).
export async function getFile(node, onProgress, signal) {
  const gen = generation
  const key = './f/' + node.nodeId
  const cached = await cacheGet('mv-files', key)
  if (cached) return cached
  const aborted = () => new DOMException('Aborted', 'AbortError')
  if (signal?.aborted) throw aborted()
  const blob = await new Promise((resolve, reject) => {
    const chunks = []
    const stream = node.download({})
    signal?.addEventListener('abort', () => { stream.destroy?.(); reject(aborted()) }, { once: true })
    stream.on('data', c => chunks.push(c))
    stream.on('progress', p => onProgress?.(p.bytesLoaded, p.bytesTotal))
    stream.on('error', reject)
    stream.on('end', () => resolve(new Blob(chunks, { type: mimeType(node.name) })))
  })
  await cachePut('mv-files', key, blob, gen)
  return blob
}

// Moves a file into MEGA's rubbish bin (restorable there); the MEGA desktop app then removes it on the PC
// and MediaVault drops its entry at the next scan.
export async function trash(node) {
  await node.delete()
  // reflect the move now instead of waiting for the server event; megajs skips that event for a node already in the bin
  const bin = node.storage.trash, parent = node.parent
  const i = parent?.children?.indexOf(node) ?? -1
  if (i >= 0) parent.children.splice(i, 1)
  node.parent = bin
  bin?.children?.push(node)
  for (const [name, key] of [['mv-files', './f/'], ['mv-thumbs', './t/'], ['mv-thumbs', './p/']]) {
    await caches.open(name).then(c => c.delete(key + node.nodeId)).catch(() => {})
  }
}

export const cachedThumb = node => cacheGet('mv-thumbs', './t/' + node.nodeId)

async function drawable(node, blob) {
  if (showsAsImage(node.name)) {
    const bmp = await createImageBitmap(blob)
    return { source: bmp, w: bmp.width, h: bmp.height, done: () => bmp.close?.() }
  }
  const url = URL.createObjectURL(blob)
  const video = document.createElement('video')
  video.muted = true
  video.playsInline = true
  video.preload = 'auto'
  let timer
  try {
    await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('video thumbnail timeout')), 10000)
      video.onerror = () => reject(new Error('video load failed'))
      // iOS decodes no frame of a never-played video, so the canvas stays black: play (muted) once, then seek
      video.onloadedmetadata = () => video.play().catch(() => {}).then(() => {
        video.pause()
        try {
          video.currentTime = Number.isFinite(video.duration) ? Math.min(2, video.duration / 2) : 0
        } catch (e) { reject(e) }
      })
      video.onseeked = resolve
      video.src = url
    })
    if (!video.videoWidth || !video.videoHeight) throw new Error('video has no frame')
  } catch (e) {
    URL.revokeObjectURL(url)
    throw e
  } finally {
    clearTimeout(timer)
  }
  return { source: video, w: video.videoWidth, h: video.videoHeight, done: () => URL.revokeObjectURL(url) }
}

export async function makeThumb(node, blob) {
  const gen = generation
  const d = await drawable(node, blob)
  try {
    const scale = Math.min(1, THUMB_EDGE / Math.max(d.w, d.h))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(d.w * scale))
    canvas.height = Math.max(1, Math.round(d.h * scale))
    canvas.getContext('2d').drawImage(d.source, 0, 0, canvas.width, canvas.height)
    const thumb = await new Promise(res => canvas.toBlob(res, 'image/jpeg', 0.8))
    if (!thumb) throw new Error('thumbnail encoding failed')
    await cachePut('mv-thumbs', './t/' + node.nodeId, thumb, gen)
    return thumb
  } finally {
    d.done()
  }
}

// Uploads into `folder`. Returns null without uploading when `known` (from knownContent) already
// holds the file's content or, for a video, its name and recording time; otherwise the new node, added to `known`.
export async function upload(folder, file, onProgress, known = new Set()) {
  const gen = generation
  // without the fingerprint the MEGA desktop app never syncs the file down to the PC
  const attributes = { c: await fingerprintFile(file, (file.lastModified || Date.now()) / 1000) }
  const keys = [contentKey(attributes.c, file.size), videoKey(file.name, (file.lastModified || 0) / 1000)].filter(Boolean)
  if (keys.some(k => known.has(k))) return null
  const taken = new Set((folder.children ?? []).map(n => n.name.toLowerCase()))
  const name = uniqueName(file.name, taken)
  const up = folder.upload({ name, size: file.size, attributes })
  up.on?.('progress', p => onProgress?.(p.bytesUploaded, p.bytesTotal))
  // a failed transfer emits 'error' on the stream; without a listener it would throw and never settle up.complete
  const done = new Promise((res, rej) => { up.on?.('error', rej); up.complete.then(res, rej) })
  await Promise.race([writeChunks(up, file), done])
  const node = await done
  keys.forEach(k => known.add(k))
  const keep = async () => {
    await cachePut('mv-files', './f/' + node.nodeId, new Blob([file], { type: mimeType(name) }), gen)
    await makeThumb(node, file).catch(() => {}) // a failed thumbnail must not fail a finished upload
  }
  // a video's copy and preview take seconds: do them after reporting the upload as done
  if (showsAsImage(name)) await keep()
  else if (file.size > STREAM_MIN) makeThumb(node, file).catch(() => {}) // too big to cache, it is streamed
  else keep().catch(() => {})
  return node
}

const CHANGES_DIR = 'changes'
const childDir = (node, name) => node.children?.find(n => n.directory && n.name === name)

// Nearest of folder and its ancestors with _MediaVault/phone.json (newest one if MEGA kept duplicates).
export function findLibrary(folder) {
  for (let root = folder; root; root = root.parent) {
    const dataDir = childDir(root, DATA_DIR)
    const exportNode = (dataDir?.children ?? [])
      .filter(n => !n.directory && n.name === 'phone.json')
      .sort((a, b) => b.timestamp - a.timestamp)[0]
    if (exportNode) return { root, dataDir, exportNode }
  }
  return null
}

// The PC's preview of a video (`name` from its export item) in _MediaVault/thumbs; null when MEGA has not synced it.
// The PC's preview of a video, cached apart from the phone's own (./t/), so it wins over a black or
// broken frame the phone grabbed itself.
export async function exportThumb(dataDir, name, node) {
  const gen = generation
  const cached = await cacheGet('mv-thumbs', './p/' + node.nodeId)
  if (cached) return cached
  const file = childDir(dataDir, 'thumbs')?.children?.find(n => !n.directory && n.name === name)
  if (!file) return null
  const thumb = new Blob([await file.downloadBuffer({})], { type: 'image/webp' })
  await cachePut('mv-thumbs', './p/' + node.nodeId, thumb, gen)
  return thumb
}

export async function loadExport(exportNode) {
  try {
    return JSON.parse(new TextDecoder().decode(await exportNode.downloadBuffer({})))
  } catch {
    return null
  }
}

export const changeNames = dataDir => new Set((childDir(dataDir, CHANGES_DIR)?.children ?? []).map(n => n.name))

export function newChangeName() {
  const hex = Array.from(crypto.getRandomValues(new Uint8Array(4)), b => b.toString(16).padStart(2, '0')).join('')
  return `${Date.now()}-${hex}.json`
}

// Writes a change file the PC applies later; returns its name. The caller reserves `name` first so a retry reuses it.
// Feeds the file to the upload stream 1 MB at a time: a whole video in memory, plus megajs's encrypted
// copy of it, gets the page killed by iOS.
async function writeChunks(stream, file) {
  const CHUNK = 1 << 20
  for (let pos = 0; pos < file.size; pos += CHUNK) {
    const chunk = new Uint8Array(await file.slice(pos, pos + CHUNK).arrayBuffer())
    if (!stream.write(chunk)) await new Promise(res => stream.once('drain', res))
  }
  stream.end()
  return new Promise(() => {}) // the upload finishes with `done`
}
// Videos above this are streamed through sw.js instead of being downloaded whole and cached.
export const STREAM_MIN = 40e6
const STREAM_CHUNK = 4 << 20
const streamed = new Map() // nodeId -> node the service worker may ask for
// The piece after the last one served, fetched while that one plays: without it the player stalls at every piece.
let ahead = null // { id, start, end, bytes: Promise }

// URL the service worker answers for `node`, or null without one (first visit, private mode).
export function streamUrl(node) {
  if (!navigator.serviceWorker?.controller) return null
  streamed.set(node.nodeId, node)
  return `./stream/${encodeURIComponent(node.nodeId)}/${encodeURIComponent(node.name)}`
}

// Answers the service worker's range requests with the decrypted bytes from MEGA.
export async function answerRange(data, port) {
  const node = streamed.get(data.id)
  if (!node) return port.postMessage({ error: 'unknown' })
  const r = parseRange(data.range, node.size, STREAM_CHUNK)
  if (!r) return port.postMessage({ invalid: true, size: node.size })
  try {
    const hit = ahead?.id === data.id && ahead.start === r.start && ahead.end === r.end ? ahead.bytes : null
    ahead = null
    const fetchIt = () => downloadRange(node, r.start, r.end)
    const bytes = await (hit ? hit.catch(fetchIt) : fetchIt())
    const next = parseRange(`bytes=${r.end + 1}-`, node.size, STREAM_CHUNK)
    if (next) {
      ahead = { id: data.id, ...next, bytes: downloadRange(node, next.start, next.end) }
      ahead.bytes.catch(() => {}) // a failed read-ahead is fetched again on request
    }
    port.postMessage({ ...r, size: node.size, type: mimeType(node.name), bytes }, [bytes.buffer])
  } catch (e) {
    port.postMessage({ error: String(e?.message || e) })
  }
}

export function downloadRange(node, start, end) {
  return new Promise((resolve, reject) => {
    const out = new Uint8Array(end - start + 1)
    let pos = 0
    // megajs's default of 4 parallel connections: one MEGA connection is too slow for 4K at double speed
    const stream = node.download({ start, end })
    stream.on('data', c => {
      if (pos < out.length) out.set(c.subarray(0, out.length - pos), pos)
      pos += c.length
    })
    stream.on('error', reject)
    stream.on('end', () => (pos >= out.length ? resolve(out) : reject(new Error('range incomplete'))))
  })
}

export async function uploadChanges(dataDir, events, name = newChangeName()) {
  const dir = childDir(dataDir, CHANGES_DIR) ?? await dataDir.mkdir(CHANGES_DIR)
  const body = new TextEncoder().encode(JSON.stringify({ version: 1, events: events }))
  const up = dir.upload({ name, size: body.length, attributes: { c: fingerprint(body, Date.now() / 1000) } }, body)
  await new Promise((res, rej) => { up.on?.('error', rej); up.complete.then(res, rej) })
  return name
}

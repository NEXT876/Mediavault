// megajs 1.3.9 is vendored (mobile/vendor): the MEGA session must not depend on code a CDN serves at runtime.
import { Storage } from './vendor/megajs-1.3.9.mjs'
import { DATA_DIR, contentKey, fingerprint, fingerprintFile, isBlankFrame, mimeType, videoKey, parseRange, showsAsImage, uniqueName } from './logic.js'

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
  stopStream()
  streamed.clear()
  for (const k of ['mv-session', 'mv-folder', 'mv-sort', 'mv-wheel', 'mv-groups']) localStorage.removeItem(k)
  for (const k of Object.keys(localStorage)) if (/^mv-(queue|sent):/.test(k)) localStorage.removeItem(k)
  await caches.delete('mv-files')
  await caches.delete('mv-thumbs')
}

async function cacheGet(cacheName, key) {
  try {
    const hit = await (await caches.open(cacheName)).match(key)
    return hit ? await hit.blob() : null
  } catch {
    return null
  }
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
// keep: false for grid thumbnails, which would otherwise store every full image of the library on the phone
export async function getFile(node, onProgress, signal, { keep = true } = {}) {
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
  if (keep) await cachePut('mv-files', key, blob, gen)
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
  for (const [name, key] of [['mv-files', './f/'], ['mv-thumbs', './t/'], ['mv-thumbs', './v/'], ['mv-thumbs', './p/']]) {
    await caches.open(name).then(c => c.delete(key + node.nodeId)).catch(() => {})
  }
}

const thumbKey = node => (showsAsImage(node.name) ? './t/' : './v/') + node.nodeId

export const cachedThumb = node => cacheGet('mv-thumbs', thumbKey(node))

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
  const release = () => {
    video.onerror = video.onseeked = video.onloadedmetadata = video.onloadeddata = video.oncanplay = null
    video.pause()
    video.removeAttribute('src')
    video.load()
    URL.revokeObjectURL(url)
  }
  let timer
  try {
    await new Promise((resolve, reject) => {
      timer = setTimeout(() => reject(new Error('video thumbnail timeout')), 10000)
      video.onerror = () => reject(new Error('video load failed'))
      video.onseeked = resolve
      // iOS decodes no frame of a never-played video, so the canvas stays black: play (muted) once, then seek
      video.onloadedmetadata = () => video.play().catch(() => {}).then(() => {
        video.pause()
        try {
          const target = Number.isFinite(video.duration) && video.duration > 0 ? Math.min(2, video.duration / 2) : 0
          if (Math.abs(target - video.currentTime) < 1e-3) {
            if (video.readyState >= 2) resolve()
            else video.onloadeddata = video.oncanplay = resolve
          } else {
            video.currentTime = target
          }
        } catch (e) { reject(e) }
      })
      video.src = url
    })
    if (!video.videoWidth || !video.videoHeight) throw new Error('video has no frame')
  } catch (e) {
    release()
    throw e
  } finally {
    clearTimeout(timer)
  }
  return { source: video, w: video.videoWidth, h: video.videoHeight, done: release }
}

export async function makeThumb(node, blob) {
  const gen = generation
  const d = await drawable(node, blob)
  try {
    const scale = Math.min(1, THUMB_EDGE / Math.max(d.w, d.h))
    const canvas = document.createElement('canvas')
    canvas.width = Math.max(1, Math.round(d.w * scale))
    canvas.height = Math.max(1, Math.round(d.h * scale))
    const ctx = canvas.getContext('2d')
    ctx.drawImage(d.source, 0, 0, canvas.width, canvas.height)
    if (!showsAsImage(node.name) && isBlankFrame(ctx.getImageData(0, 0, canvas.width, canvas.height).data)) {
      throw new Error('video frame is blank')
    }
    const thumb = await new Promise(res => canvas.toBlob(res, 'image/jpeg', 0.8))
    if (!thumb) throw new Error('thumbnail encoding failed')
    await cachePut('mv-thumbs', thumbKey(node), thumb, gen)
    return thumb
  } finally {
    d.done()
  }
}

// Uploads into `folder`. Returns null without uploading when `known` (from knownContent) already
// holds the file's content or, for a video, its name and recording time; otherwise the new node, added to `known`.
// `signal` stops feeding the file: MEGA only creates it once all of its bytes are there.
// shortcut: a small file already handed over completely still appears after a cancel, delete it there if that matters.
export async function upload(folder, file, onProgress, known = new Set(), signal = undefined) {
  const gen = generation
  // without the fingerprint the MEGA desktop app never syncs the file down to the PC
  const attributes = { c: await fingerprintFile(file, (file.lastModified || Date.now()) / 1000) }
  const keys = [contentKey(attributes.c, file.size), videoKey(file.name, (file.lastModified || 0) / 1000)].filter(Boolean)
  if (keys.some(k => known.has(k))) return null
  signal?.throwIfAborted()
  const taken = new Set((folder.children ?? []).map(n => n.name.toLowerCase()))
  const name = uniqueName(file.name, taken)
  const up = folder.upload({ name, size: file.size, attributes })
  up.on?.('progress', p => onProgress?.(p.bytesUploaded, p.bytesTotal))
  // a failed transfer emits 'error' on the stream; without a listener it would throw and never settle up.complete
  const writeState = { aborted: false, onAbort: null }
  const stopWrite = () => { writeState.aborted = true; writeState.onAbort?.() }
  const done = new Promise((res, rej) => { up.on?.('error', rej); up.complete.then(res, rej); signal?.addEventListener('abort', () => rej(signal.reason), { once: true }) })
  done.then(stopWrite, stopWrite)
  const writing = writeChunks(up, file, writeState)
  writing.catch(() => {})
  await Promise.race([writing, done])
  const node = await done
  if (gen !== generation) return node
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

// Nearest of folder and its ancestors with _MediaVault/phone.json (newest one if MEGA kept duplicate folders or files).
export function findLibrary(folder) {
  for (let root = folder; root; root = root.parent) {
    const matches = (root.children ?? [])
      .filter(d => d.directory && d.name === DATA_DIR)
      .flatMap(dataDir => (dataDir.children ?? [])
        .filter(n => !n.directory && n.name === 'phone.json')
        .map(exportNode => ({ root, dataDir, exportNode })))
      .sort((a, b) => (b.exportNode.timestamp ?? 0) - (a.exportNode.timestamp ?? 0))
    if (matches[0]) return matches[0]
  }
  return null
}

// The PC's preview of a video (`name` from its export item) in _MediaVault/thumbs; null when MEGA has not synced it.
// The PC's preview of a video, cached apart from the phone's own (./v/), so it wins over a frame
// the phone grabbed itself.
export async function exportThumb(dataDir, name, node) {
  const gen = generation
  const cached = await cacheGet('mv-thumbs', './p/' + node.nodeId)
  if (cached) return cached
  const file = childDir(dataDir, 'thumbs')?.children?.find(n => !n.directory && n.name === name)
  if (!file) return null
  const buf = await file.downloadBuffer({})
  if (!buf?.byteLength) return null
  const thumb = new Blob([buf], { type: 'image/webp' })
  await cachePut('mv-thumbs', './p/' + node.nodeId, thumb, gen)
  return thumb
}

function parseExportObject(raw) {
  const parsed = JSON.parse(typeof raw === 'string' ? raw : new TextDecoder().decode(raw))
  return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : null
}

export async function cachedExport(rootId) {
  if (!rootId) return null
  const blob = await cacheGet('mv-files', './e/' + rootId)
  if (!blob) return null
  try {
    return parseExportObject(await blob.text())
  } catch (e) {
    console.warn('cached phone.json parse failed', e)
    return null
  }
}

export async function saveCachedExport(rootId, data, gen = generation) {
  if (!rootId || !data || typeof data !== 'object' || Array.isArray(data)) return
  const blob = new Blob([JSON.stringify(data)], { type: 'application/json' })
  await cachePut('mv-files', './e/' + rootId, blob, gen)
}

export async function loadExport(exportNode, { timeoutMs = 12000 } = {}) {
  if (!exportNode) return null
  const ctrl = new AbortController()
  let timer
  const timeout = new Promise((_, reject) => {
    timer = setTimeout(() => {
      const err = new DOMException('Timeout', 'AbortError')
      ctrl.abort(err)
      reject(err)
    }, timeoutMs)
  })
  try {
    const download = (
      exportNode.key instanceof Uint8Array &&
      exportNode.key.length === 32 &&
      exportNode.size > 0 &&
      exportNode.api &&
      globalThis.crypto?.subtle
    )
      ? downloadRange(exportNode, 0, exportNode.size - 1, ctrl.signal)
      : exportNode.downloadBuffer({ handleRetries: (_tries, err, cb) => cb(err) })
    download.catch(() => {})
    const raw = await Promise.race([download, timeout])
    return parseExportObject(raw)
  } catch (e) {
    console.warn('phone.json load failed', e)
    return null
  } finally {
    clearTimeout(timer)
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
async function writeChunks(stream, file, state = { aborted: false, onAbort: null }) {
  const CHUNK = 1 << 20
  for (let pos = 0; pos < file.size; pos += CHUNK) {
    if (state.aborted) return
    const chunk = new Uint8Array(await file.slice(pos, pos + CHUNK).arrayBuffer())
    if (state.aborted) return
    if (!stream.write(chunk)) {
      await new Promise(res => {
        const finish = () => {
          state.onAbort = null
          stream.off?.('drain', finish)
          stream.removeListener?.('drain', finish)
          res()
        }
        state.onAbort = finish
        stream.once('drain', finish)
      })
    }
  }
  if (state.aborted) return
  stream.end()
  return new Promise(res => { state.onAbort = res }) // settles when aborted or `done` completes
}
// Videos above this are streamed through sw.js instead of being downloaded whole and cached.
export const STREAM_MIN = 10e6
export const STREAM_BLOCK = 2 << 20
export const STREAM_SERVE_MAX = 4 << 20
export const STREAM_AHEAD = 12
export const STREAM_MAX_BLOCKS = 20
const STREAM_SUB_CHUNK = 1 << 20
const STREAM_CONNS = 4
const PREFETCH_CONCURRENCY = 3
const PREFETCH_BLOCK_CONNS = 2
const PROBE_MAX = 16
const MIN_EARLY_SLICE = 65536
const streamed = new Map() // nodeId -> node the service worker may ask for
let active = null // { node, url, resolvedUrl, key, resolvedKey, blocks, probes, prefetchRun, prefetchHead, prefetchWorkers, demand, waiters }

export function stopStream() {
  streamed.clear()
  if (!active) return
  const s = active
  active = null
  s.prefetchRun++
  for (const ctrl of s.probes) ctrl.abort()
  s.probes.clear()
  for (const entry of s.blocks.values()) entry.ctrl.abort()
  s.blocks.clear()
  s.waiters.splice(0).forEach(fn => fn())
}

function getStream(node) {
  if (active?.node === node) return active
  stopStream()
  active = {
    node, url: null, resolvedUrl: null, key: null, resolvedKey: null,
    blocks: new Map(), probes: new Set(),
    prefetchRun: 0, prefetchHead: 0, prefetchWorkers: 0, demand: 0, waiters: [],
  }
  return active
}

const abortError = signal => signal?.reason ?? new DOMException('Aborted', 'AbortError')

function sleepAbortable(ms, signal) {
  if (signal?.aborted) return Promise.reject(abortError(signal))
  return new Promise((resolve, reject) => {
    const onAbort = () => { clearTimeout(t); reject(abortError(signal)) }
    const t = setTimeout(() => { signal?.removeEventListener('abort', onAbort); resolve() }, ms)
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

function requestDownloadUrl(node) {
  const req = { a: 'g', g: 1, ssl: globalThis.isSecureContext ? 2 : 0 }
  if (node.nodeId) req.n = node.nodeId
  else if (Array.isArray(node.downloadId)) { req._querystring = { n: node.downloadId[0] }; req.n = node.downloadId[1] }
  else req.p = node.downloadId
  return new Promise((resolve, reject) => {
    node.api.request(req, (err, res) => {
      if (err) return reject(err)
      if (typeof res?.g !== 'string' || !res.g.startsWith('http')) {
        return reject(new Error('MEGA servers returned an invalid response, maybe caused by rate limit'))
      }
      resolve(res.g)
    })
  })
}

function getDownloadUrl(s) {
  if (!s.url) {
    const p = requestDownloadUrl(s.node).then(url => {
      if (s.url === p) s.resolvedUrl = url
      return url
    }, err => {
      if (s.url === p) { s.url = null; s.resolvedUrl = null }
      throw err
    })
    s.url = p
  }
  return s.url
}

function getAesKey(s) {
  if (!s.key) {
    const k = s.node.key
    const raw = new Uint8Array(16)
    for (let i = 0; i < 16; i++) raw[i] = k[i] ^ k[16 + i]
    const p = crypto.subtle.importKey('raw', raw, { name: 'AES-CTR' }, false, ['decrypt']).then(ck => {
      if (s.key === p) s.resolvedKey = ck
      return ck
    }, err => {
      if (s.key === p) { s.key = null; s.resolvedKey = null }
      throw err
    })
    s.key = p
  }
  return s.key
}

async function decryptCtr(keyBytes, cryptoKey, apiStart, cipher) {
  const counter = new Uint8Array(16)
  counter.set(keyBytes.subarray(16, 24), 0)
  new DataView(counter.buffer).setBigUint64(8, BigInt(apiStart / 16), false)
  return new Uint8Array(await crypto.subtle.decrypt({ name: 'AES-CTR', counter, length: 64 }, cryptoKey, cipher))
}

async function fetchPart(s, a, b, signal) {
  let refreshed = false
  for (let attempt = 0; ; ) {
    if (signal?.aborted) throw abortError(signal)
    const urlPromise = getDownloadUrl(s)
    const base = s.url === urlPromise && s.resolvedUrl ? s.resolvedUrl : await urlPromise
    if (signal?.aborted) throw abortError(signal)
    try {
      const resp = await s.node.api.fetch(`${base}/${a}-${b}`, signal ? { signal } : {})
      if (resp.status === 509) {
        const timeLimit = resp.headers?.get?.('x-mega-time-left')
        const err = new Error(`Bandwidth limit reached: ${timeLimit} seconds until it resets`)
        err.fatal = true
        err.timeLimit = timeLimit
        throw err
      }
      if ((resp.status === 403 || resp.status === 404 || resp.status === 410) && !refreshed) {
        refreshed = true
        if (s.url === urlPromise) { s.url = null; s.resolvedUrl = null }
        continue
      }
      if (resp.status !== 200) throw new Error(`MEGA returned a ${resp.status} status code`)
      const buf = new Uint8Array(await resp.arrayBuffer())
      if (signal?.aborted) throw abortError(signal)
      const len = b - a + 1
      if (buf.byteLength < len) throw new Error('range incomplete')
      return buf.byteLength === len ? buf : buf.subarray(0, len)
    } catch (e) {
      if (signal?.aborted || e?.name === 'AbortError' || e?.fatal || ++attempt >= 3) throw e
      await sleepAbortable(250 * attempt, signal)
    }
  }
}

function downloadRangeLegacy(node, start, end, signal) {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(abortError(signal))
    const out = new Uint8Array(end - start + 1)
    let pos = 0
    // megajs treats `options.end === 0` as null (downloading the whole file); clamp to 1 and stop once filled
    const stream = node.download({ start, end: end || 1 })
    const onAbort = () => { stream.destroy?.(); reject(abortError(signal)) }
    signal?.addEventListener('abort', onAbort, { once: true })
    stream.on('data', c => {
      if (pos < out.length) out.set(c.subarray(0, out.length - pos), pos)
      pos += c.length
      if (pos >= out.length && end === 0) stream.destroy?.()
    })
    stream.on('error', err => { signal?.removeEventListener('abort', onAbort); reject(err) })
    stream.on('end', () => {
      signal?.removeEventListener('abort', onAbort)
      pos >= out.length ? resolve(out) : reject(new Error('range incomplete'))
    })
  })
}

async function fetchRange(s, start, end, signal, conns = STREAM_CONNS) {
  if (signal?.aborted) throw abortError(signal)
  if (!(s.node.key instanceof Uint8Array && s.node.key.length === 32 && globalThis.crypto?.subtle)) {
    return downloadRangeLegacy(s.node, start, end, signal)
  }
  const apiStart = start - (start % 16)
  const parts = []
  for (let pos = apiStart; pos <= end; pos += STREAM_SUB_CHUNK) {
    parts.push([pos, Math.min(end, pos + STREAM_SUB_CHUNK - 1)])
  }
  const cryptoKey = s.resolvedKey ?? await getAesKey(s)
  if (signal?.aborted) throw abortError(signal)
  const out = new Uint8Array(end - start + 1)
  let next = 0
  const worker = async () => {
    while (next < parts.length) {
      const [a, b] = parts[next++]
      const cipher = await fetchPart(s, a, b, signal)
      if (signal?.aborted) throw abortError(signal)
      const plain = await decryptCtr(s.node.key, cryptoKey, a, cipher)
      const trim = Math.max(0, start - a)
      out.set(plain.subarray(trim), (a + trim) - start)
    }
  }
  await Promise.all(Array.from({ length: Math.min(conns, parts.length) }, worker))
  return out
}

function touch(s, idx) {
  const entry = s.blocks.get(idx)
  if (!entry) return null
  s.blocks.delete(idx)
  s.blocks.set(idx, entry)
  return entry
}

function evict(s, keepFrom, keepTo) {
  while (s.blocks.size > STREAM_MAX_BLOCKS) {
    let victim = null
    for (const [idx, entry] of s.blocks) {
      if ((idx >= keepFrom && idx <= keepTo) || (entry.demand && entry.bytes === null)) continue
      victim = [idx, entry]
      break
    }
    if (!victim) break
    victim[1].ctrl.abort()
    s.blocks.delete(victim[0])
  }
}

function cancelStalePrefetches(s, fromBlock, toBlock) {
  for (const [idx, entry] of s.blocks) {
    if (!entry.demand && !entry.tail && entry.bytes === null && (idx < fromBlock || idx > toBlock)) {
      entry.ctrl.abort()
      s.blocks.delete(idx)
    }
  }
}

function loadBlock(s, idx, isPrefetch, tail = false) {
  const existing = touch(s, idx)
  if (existing) {
    if (!isPrefetch) existing.demand = true
    return existing
  }
  const start = idx * STREAM_BLOCK
  const end = Math.min(s.node.size - 1, start + STREAM_BLOCK - 1)
  const entry = { bytes: null, promise: null, ctrl: new AbortController(), demand: !isPrefetch, tail }
  const conns = isPrefetch ? PREFETCH_BLOCK_CONNS : STREAM_CONNS
  entry.promise = fetchRange(s, start, end, entry.ctrl.signal, conns).then(bytes => {
    entry.bytes = bytes
    return bytes
  }, err => {
    if (s.blocks.get(idx) === entry) s.blocks.delete(idx)
    throw err
  })
  entry.promise.catch(() => {}) // aborted or failed prefetches stay handled when awaited or on next demand
  s.blocks.set(idx, entry)
  evict(s, idx, idx + STREAM_AHEAD)
  return entry
}

function releaseDemand(s) {
  s.demand--
  if (s.demand === 0) s.waiters.splice(0).forEach(fn => fn())
}

function schedulePrefetch(s, fromBlock) {
  const totalBlocks = Math.ceil(s.node.size / STREAM_BLOCK)
  const endBlock = Math.min(totalBlocks - 1, fromBlock + STREAM_AHEAD - 1)
  cancelStalePrefetches(s, Math.max(0, fromBlock - 1), endBlock)
  s.prefetchHead = fromBlock
  if (fromBlock >= totalBlocks) return
  const run = s.prefetchRun
  const spawn = () => {
    s.prefetchWorkers++
    ;(async () => {
      try {
        while (active === s && s.prefetchRun === run) {
          while (s.demand > 0 && active === s && s.prefetchRun === run) {
            await new Promise(res => s.waiters.push(res))
          }
          if (active !== s || s.prefetchRun !== run) break
          const head = s.prefetchHead
          const limit = Math.min(totalBlocks, head + STREAM_AHEAD)
          let idx = -1
          for (let i = head; i < limit; i++) {
            if (!s.blocks.has(i)) { idx = i; break }
          }
          if (idx < 0) break
          const entry = loadBlock(s, idx, true)
          try {
            await entry.promise
          } catch {
            if (!entry.ctrl.signal.aborted && s.prefetchHead === head) break
          }
        }
      } finally {
        s.prefetchWorkers--
      }
    })()
  }
  for (let n = PREFETCH_CONCURRENCY - s.prefetchWorkers; n > 0; n--) spawn()
}

// URL the service worker answers for `node`, or null without one (first visit, private mode).
export function streamUrl(node) {
  if (!navigator.serviceWorker?.controller) return null
  const s = getStream(node)
  streamed.set(node.nodeId, node)
  const totalBlocks = Math.ceil(node.size / STREAM_BLOCK)
  // Warm up the tail block first: iPhone .mov files store their moov index at the end of the file.
  if (totalBlocks > 1) loadBlock(s, totalBlocks - 1, true, true)
  schedulePrefetch(s, 0)
  return `./stream/${encodeURIComponent(node.nodeId)}/${encodeURIComponent(node.name)}`
}

// True when the download behind the streamed video broke, so a player error is not about its format.
export const streamFailed = () => !!active?.failed

// Answers the service worker's range requests with the decrypted bytes from MEGA.
export async function answerRange(data, port) {
  const node = streamed.get(data.id)
  if (!node) return port.postMessage({ error: 'unknown' })
  if (active && active.node !== node) return port.postMessage({ error: 'stopped' })
  const r = parseRange(data.range, node.size, STREAM_BLOCK)
  if (!r) return port.postMessage({ invalid: true, size: node.size })
  const s = getStream(node)
  const totalBlocks = Math.ceil(node.size / STREAM_BLOCK)
  const firstBlock = Math.floor(r.start / STREAM_BLOCK)
  const len = r.end - r.start + 1
  if (len <= PROBE_MAX && !s.blocks.get(firstBlock)?.bytes) {
    const ctrl = new AbortController()
    s.probes.add(ctrl)
    try {
      const bytes = await fetchRange(s, r.start, r.end, ctrl.signal)
      if (active === s) schedulePrefetch(s, firstBlock)
      return port.postMessage({ ...r, size: node.size, type: mimeType(node.name), bytes }, [bytes.buffer])
    } catch (e) {
      if (e?.name !== 'AbortError') s.failed = true
      return port.postMessage({ error: String(e?.message || e) })
    } finally {
      s.probes.delete(ctrl)
    }
  }
  let end = r.end
  const blockEnd = Math.min(node.size - 1, (firstBlock + 1) * STREAM_BLOCK - 1)
  const fullReq = parseRange(data.range, node.size, node.size)
  if (fullReq && fullReq.end > r.end) {
    if (
      end > blockEnd &&
      blockEnd - r.start + 1 >= MIN_EARLY_SLICE &&
      s.blocks.get(firstBlock)?.bytes && !s.blocks.get(firstBlock + 1)?.bytes
    ) {
      end = blockEnd
    } else if (s.blocks.get(firstBlock)?.bytes) {
      // Serve up to STREAM_SERVE_MAX of contiguous already-cached blocks in one 206 response
      // so AVFoundation buffers deeper and makes fewer Service Worker round-trips at 2x speed.
      const maxEnd = Math.min(fullReq.end, r.start + STREAM_SERVE_MAX - 1)
      let b = firstBlock
      while (b + 1 < totalBlocks && s.blocks.get(b + 1)?.bytes) {
        const nextEnd = Math.min(node.size - 1, (b + 2) * STREAM_BLOCK - 1)
        end = Math.min(maxEnd, nextEnd)
        b++
        if (end >= maxEnd) break
      }
    }
  }
  const lastBlock = Math.floor(end / STREAM_BLOCK)
  // A .mov moov read at EOF must not abort the already-running prefetch at the start of the video.
  const isTailRead = totalBlocks > STREAM_AHEAD && firstBlock >= totalBlocks - 2 && lastBlock === totalBlocks - 1
  if (!isTailRead) cancelStalePrefetches(s, firstBlock, lastBlock + STREAM_AHEAD)
  const entries = []
  let needNetwork = false
  for (let idx = firstBlock; idx <= lastBlock; idx++) {
    const entry = loadBlock(s, idx, false)
    if (entry.bytes === null) needNetwork = true
    entries.push(entry)
  }
  if (needNetwork) s.demand++
  try {
    const buffers = await Promise.all(entries.map(e => e.bytes ?? e.promise))
    const outLen = end - r.start + 1
    let bytes
    if (entries.length === 1) {
      const offset = r.start - firstBlock * STREAM_BLOCK
      bytes = buffers[0].slice(offset, offset + outLen)
    } else {
      bytes = new Uint8Array(outLen)
      let pos = 0
      for (let i = 0; i < buffers.length; i++) {
        const idx = firstBlock + i
        const bStart = idx * STREAM_BLOCK
        const sliceFrom = i === 0 ? r.start - bStart : 0
        const sliceTo = Math.min(buffers[i].length, sliceFrom + (outLen - pos))
        bytes.set(buffers[i].subarray(sliceFrom, sliceTo), pos)
        pos += sliceTo - sliceFrom
      }
    }
    if (active === s && !isTailRead) schedulePrefetch(s, lastBlock + 1)
    port.postMessage({ start: r.start, end, fullEnd: fullReq?.end ?? end, size: node.size, type: mimeType(node.name), bytes }, [bytes.buffer])
  } catch (e) {
    if (e?.name !== 'AbortError') s.failed = true
    port.postMessage({ error: String(e?.message || e) })
  } finally {
    if (needNetwork) releaseDemand(s)
  }
}

export function downloadRange(node, start, end, signal) {
  const s = active?.node === node ? active : { node, url: null, resolvedUrl: null, key: null, resolvedKey: null }
  return fetchRange(s, start, end, signal)
}

export async function uploadChanges(dataDir, events, name = newChangeName()) {
  const dir = childDir(dataDir, CHANGES_DIR) ?? await dataDir.mkdir(CHANGES_DIR)
  const body = new TextEncoder().encode(JSON.stringify({ version: 1, events: events }))
  const up = dir.upload({ name, size: body.length, attributes: { c: fingerprint(body, Date.now() / 1000) } }, body)
  await new Promise((res, rej) => { up.on?.('error', rej); up.complete.then(res, rej) })
  return name
}

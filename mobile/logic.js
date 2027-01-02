export const DATA_DIR = '_MediaVault' // PC <-> phone data folder inside the library

const IMAGES = ['png', 'jpg', 'jpeg', 'bmp', 'webp']
const VIDEOS = ['mp4', 'mkv', 'avi', 'mov', 'webm', 'm4v', 'wmv', 'gif'] // GIFs sit with the videos, like on the PC
const MIME = {
  png: 'image/png', jpg: 'image/jpeg', jpeg: 'image/jpeg', bmp: 'image/bmp', webp: 'image/webp',
  mp4: 'video/mp4', mkv: 'video/x-matroska', avi: 'video/x-msvideo', mov: 'video/quicktime',
  webm: 'video/webm', m4v: 'video/x-m4v', wmv: 'video/x-ms-wmv', gif: 'image/gif',
}

const ext = name => (name.includes('.') ? name.split('.').pop().toLowerCase() : '')

export function mediaKind(name) {
  const e = ext(name)
  return IMAGES.includes(e) ? 'image' : VIDEOS.includes(e) ? 'video' : null
}

// A video tab entry the browser shows as an image (GIF) instead of in a <video> player.
export const showsAsImage = name => mediaKind(name) === 'image' || ext(name) === 'gif'

// Byte range for an HTTP Range header ('bytes=a-b', 'bytes=a-', 'bytes=-n') of a file of `size`
// bytes, cut to at most `max` bytes; the player asks for the rest. null when it lies outside the file.
export function parseRange(header, size, max) {
  const m = /^bytes=(\d*)-(\d*)$/.exec(String(header).trim())
  if (!m || (!m[1] && !m[2])) return null
  let start = m[1] ? Number(m[1]) : Math.max(0, size - Number(m[2]))
  let end = m[1] && m[2] ? Math.min(Number(m[2]), size - 1) : size - 1
  if (start >= size || start > end) return null
  return { start, end: Math.min(end, start + max - 1) }
}

export const mimeType = name => (Object.hasOwn(MIME, ext(name)) ? MIME[ext(name)] : 'application/octet-stream')

export function collectMedia(folder) {
  return (folder.children ?? []).flatMap(n =>
    n.directory ? (n.name === DATA_DIR ? [] : collectMedia(n)) : mediaKind(n.name) ? [n] : [])
}

// Every folder under root (Cloud Drive, so not Rubbish Bin/Inbox/shares) with its path and media count.
export function listFolders(root) {
  const out = []
  const walk = (dir, prefix) => {
    for (const n of dir.children ?? []) {
      if (!n.directory || n.name === DATA_DIR) continue
      const path = prefix + (n.name ?? '?')
      out.push({ node: n, path, count: collectMedia(n).length })
      walk(n, path + ' / ')
    }
  }
  walk(root, '')
  return out.sort((a, b) => a.path.localeCompare(b.path, 'de', { numeric: true, sensitivity: 'base' }))
}

const compare = (a, b) => a.localeCompare(b, 'de', { numeric: true, sensitivity: 'base' })
const byName = (a, b) => compare(a.name, b.name)

// label: what the tile shows, so "name" order follows it
// itemOf gives the item behind the orders "score" and "watched"; files without one come last.
export function sortEntries(nodes, mode, label = n => n.name, itemOf = () => null) {
  const desc = value => (a, b) => (value(b) - value(a)) || byName(a, b)
  const cmp = mode === 'date' ? desc(n => n.timestamp)
    : mode === 'score' ? desc(n => itemOf(n)?.score ?? 0)
    : mode === 'watched' ? desc(n => itemOf(n)?.last_watched ?? 0)
    : (a, b) => compare(label(a), label(b)) || byName(a, b)
  return [...nodes].sort(cmp)
}

export function uniqueName(name, taken) {
  const dot = name.lastIndexOf('.')
  const [stem, suffix] = dot > 0 ? [name.slice(0, dot), name.slice(dot)] : [name, '']
  let pick = name
  for (let i = 2; taken.has(pick.toLowerCase()); i++) pick = `${stem}-${i}${suffix}`
  taken.add(pick.toLowerCase())
  return pick
}

// fetch() rejects with a TypeError whose text differs per browser; other TypeErrors are bugs, not offline
export const isNetworkError = e =>
  e instanceof TypeError && /load failed|failed to fetch|networkerror|network connection/i.test(e.message)

// What went wrong, without the full stop. megajs errors carry MEGA's code in the message.
export function errorText(e, online = true) {
  const m = String(e?.message ?? e)
  return !online || isNetworkError(e) ? 'Keine Verbindung'
    : /OVERQUOTA/.test(m) ? 'Der MEGA-Speicher ist voll'
    : /EACCESS/.test(m) ? 'MEGA erlaubt hier keine Änderungen'
    : /EAGAIN|ERATELIMIT|ETEMPUNAVAIL|ETOOMANY/.test(m) ? 'MEGA ist gerade überlastet'
    : 'MEGA hat einen Fehler gemeldet'
}

// '/'-joined names from below root down to node (the key in phone.json), null if node is not under root.
export function relPath(node, root) {
  const names = []
  for (let n = node; n; n = n.parent) {
    if (n === root) return names.join('/')
    names.unshift(n.name)
  }
  return null
}

export const RATING_DELTA = { 1: -10, 2: -5, 3: 0, 4: 5, 5: 10 }
const clamp = v => Math.min(100, Math.max(1, v))

// Same rules as mediavault/phone.py: events by ascending `at`, paths case-insensitive, unknown paths dropped.
export function applyEvents(items, events) {
  const out = Object.fromEntries(Object.entries(items).map(([k, v]) => [k, { ...v }]))
  const keys = new Map()
  for (const k of Object.keys(out)) if (!keys.has(k.toLowerCase())) keys.set(k.toLowerCase(), k)
  for (const e of [...events].sort((a, b) => a.at - b.at)) {
    const it = out[keys.get(e.path.toLowerCase())]
    if (!it) continue
    if (e.kind === 'set') { it.score = clamp(e.value); continue }
    if (e.kind === 'rate') { it.score = clamp(it.score + RATING_DELTA[e.value]); it.ratings++ }
    it.watched++
    it.last_watched = Math.max(it.last_watched, e.at)
  }
  return out
}

// Sent batches worth keeping. The export already contains applied batches; a confirmed batch that is neither applied
// nor on MEGA (applied/uploaded: Sets of names) was rejected by the PC.
export const liveBatches = (sent, applied, uploaded) =>
  sent.filter(b => !applied.has(b.name) && (b.pending || uploaded.has(b.name)))

// Items with a very low score are hidden and never picked at random (mediavault/models/media.py sorted_out).
// Derived from the score, so an item comes back as soon as it rises. Files without MediaVault data never count.
export const SORTED_OUT_MAX = 20
export const sortedOut = item => !!item && item.score <= SORTED_OUT_MAX

export const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`

export const scoreTier = score => (score >= 75 ? 'high' : score >= 50 ? 'mid' : score >= 25 ? 'low' : 'bad')

// Weight of mediavault/database.py get_random; `now` and last_watched are unix seconds.
export function smartWeight(item, now) {
  const { score, watched, last_watched } = item ?? { score: 50, watched: 0, last_watched: 0 }
  let w = (score + 20) * 0.85 ** watched
  if (last_watched > 0) {
    const days = (now - last_watched) / 86400
    if (days < 1) w *= 0.3
    else if (days < 7) w *= 0.6
  }
  return Math.max(1, w)
}

// Nodes of one of `kinds` ('image'|'video'), without sorted-out ones, whose current group (itemOf(node)?.group) is in `groups` (null = any group).
export function randomPool(nodes, { kinds, groups }, itemOf) {
  return nodes.filter(n => kinds.includes(mediaKind(n.name)) && !sortedOut(itemOf(n)) && (!groups || groups.includes(itemOf(n)?.group)))
}

// One element of pool (null if empty); `recent` is skipped unless it would empty the pool; weightOf null = uniform.
export function pickRandom(pool, weightOf, recent, rnd = Math.random) {
  const rest = pool.filter(x => !recent.includes(x))
  const from = rest.length ? rest : pool
  if (!from.length) return null
  if (!weightOf) return from[Math.floor(rnd() * from.length)]
  const weights = from.map(weightOf)
  let r = rnd() * weights.reduce((a, b) => a + b, 0)
  return from.find((_, i) => (r -= weights[i]) < 0) ?? from.at(-1)
}

// Port of mediavault/extras/wheel/page.py target_angle: end angle (deg) that puts slice `index` under the top pointer.
export function targetAngle(current, index, count, turns) {
  const mod = (a, n) => ((a % n) + n) % n
  const slice = 360 / count
  const targetMod = mod(-(index * slice + slice / 2), 360)
  let target = current + turns * 360
  target += mod(targetMod - target, 360)
  if (target - current < 3.2 * 360) target += 360
  return target
}

// Port of mediavault/extras/wheel/page.py parse_entries: one trimmed entry per non-empty line.
export const parseEntries = text => text.split(/\r?\n/).map(l => l.trim()).filter(Boolean)

// Port of _contrast_color: weighted sum of the sRGB channels (not linearised, like the PC), '#rrggbb' in.
export function luminance(hex) {
  const [r, g, b] = [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255)
  return 0.2126 * r + 0.7152 * g + 0.0722 * b
}
export const contrastColor = hex => (luminance(hex) > 0.52 ? '#11141c' : '#ffffff')

// Wheel label orientation. mid = middle of a slice in degrees clockwise from the top. Labels run along the radius:
// on the right half they read outward, on the left half they are flipped (read inward), so none is upside down.
// Deliberately differs from the PC wheel, whose `90 < mid <= 270` test leaves labels at the bottom right and top left upside down.
export const labelFlipped = mid => mid > 180 && mid < 360

// ---- MEGA file fingerprint ----
// The MEGA desktop app only syncs cloud files down that carry a fingerprint attribute ("c"),
// which megajs does not set. Same algorithm as the MEGA SDK (FileFingerprint::genfingerprint).
const CRC_TABLE = Array.from({ length: 256 }, (_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})

function crc32(bytes, crc = 0) {
  crc = ~crc >>> 0
  for (const b of bytes) crc = CRC_TABLE[(crc ^ b) & 0xff] ^ (crc >>> 8)
  return ~crc >>> 0
}

const base64url = bytes => btoa(String.fromCharCode(...bytes)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')

// `bytes`: the whole file (Uint8Array); `mtime`: modification time in seconds.
export function fingerprint(bytes, mtime) {
  return fingerprintOf(bytes.length, (offset, length) => bytes.subarray(offset, offset + length), mtime)
}

// Same as fingerprint for a File or Blob, reading only the sampled blocks of a large file instead of all of it.
export async function fingerprintFile(file, mtime) {
  if (file.size <= 8192) return fingerprint(new Uint8Array(await file.arrayBuffer()), mtime)
  const blocks = new Map()
  await Promise.all(sampleOffsets(file.size).map(async o => {
    blocks.set(o, new Uint8Array(await file.slice(o, o + SAMPLE).arrayBuffer()))
  }))
  return fingerprintOf(file.size, offset => blocks.get(offset), mtime)
}

const SAMPLE = 64, SAMPLES = 32 // 4 parts of 32 samples of 64 bytes, spread over the file
function sampleOffsets(size) {
  return Array.from({ length: 4 * SAMPLES }, (_, k) => Math.floor((size - SAMPLE) * k / (4 * SAMPLES - 1)))
}

// read(offset, length) returns those bytes of the file
function fingerprintOf(size, read, mtime) {
  const crc = new Uint8Array(16)
  const view = new DataView(crc.buffer)
  if (size <= 16) {
    crc.set(read(0, size))
  } else if (size <= 8192) {
    for (let i = 0; i < 4; i++) {
      const from = Math.floor(i * size / 4)
      view.setUint32(i * 4, crc32(read(from, Math.floor((i + 1) * size / 4) - from)))
    }
  } else {
    const offsets = sampleOffsets(size)
    for (let i = 0; i < 4; i++) {
      let c = 0
      for (let j = 0; j < SAMPLES; j++) c = crc32(read(offsets[i * SAMPLES + j], SAMPLE), c)
      view.setUint32(i * 4, c)
    }
  }
  const time = []
  for (let t = Math.max(0, Math.floor(mtime)); t > 0; t = Math.floor(t / 256)) time.push(t % 256)
  return base64url([...crc, time.length, ...time])
}

// Identity of a file's content: size and the checksum part of its MEGA fingerprint, without the
// modification time, so the same picture saved at another time still matches. '' without a fingerprint.
// shortcut: big files are compared by 4 KB of samples (as MEGA does); a full hash would need the whole download.
export const contentKey = (fp, size) => (typeof fp === 'string' && fp.length >= 22 ? `${size}:${fp.slice(0, 21)}` : '')

// iOS hands out a picked video sometimes as the original, sometimes converted, so its bytes differ from pick to
// pick; its name and recording time (the file date) stay. A video's identity: name and that time in seconds.
// '' without a usable time.
export function videoKey(name, mtime) {
  if (!name || mediaKind(name) !== 'video' || !(mtime > 0)) return ''
  return `${name.replace(/\.[^.]*$/, '').toLowerCase()}|${Math.floor(mtime)}`
}

// The modification time stored in a MEGA fingerprint (after the 16 checksum bytes: count, then little-endian bytes).
export function fingerprintTime(fp) {
  if (typeof fp !== 'string' || fp.length < 23) return 0
  try {
    const bytes = Uint8Array.from(atob(fp.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
    if (bytes.length < 17) return 0
    let t = 0
    for (let i = bytes[16]; i > 0; i--) t = t * 256 + (bytes[16 + i] ?? 0)
    return t
  } catch {
    return 0
  }
}

// contentKey and videoKey of every file in `nodes` that carries a fingerprint (PC uploads and phone uploads since the fix)
export const knownContent = nodes => new Set(nodes.flatMap(n => {
  const time = fingerprintTime(n.attributes?.c)
  // also without the '-2' a taken name got; only here, so a picked 'trip-2' is not taken for a stored 'trip-1'
  return [contentKey(n.attributes?.c, n.size), videoKey(n.name, time), videoKey(n.name?.replace(/-\d+(?=\.[^.]*$)/, ''), time)]
}).filter(Boolean))

// megajs stops following MEGA's changes for good once iOS cuts its connection in the background, so the app
// would keep showing old files and an old phone.json. After a longer break it starts over (unless busy).
export const RELOAD_AFTER = 120e3
export const reloadOnReturn = (hiddenMs, busy) => !busy && hiddenMs >= RELOAD_AFTER

// Waits out a network drop: at least `ms` and as long as the device is offline. Ends early once cancelled.
export async function retryPause(ms, { online, cancelled, step = 500 }) {
  const end = Date.now() + ms
  while (!cancelled() && (Date.now() < end || !online())) await new Promise(r => setTimeout(r, step))
}

// True when an RGBA pixel buffer is effectively blank or all-black (e.g. an iOS video frame
// drawn before decoding completed, or a pure black fade). Samples up to ~1024 pixels.
export function isBlankFrame(rgba) {
  const pixels = Math.floor((rgba?.length ?? 0) / 4)
  if (!pixels) return true
  const step = Math.max(1, Math.floor(pixels / 1024))
  let sampled = 0, lit = 0
  for (let i = 0; i < pixels; i += step) {
    const o = i * 4
    sampled++
    if (rgba[o + 3] > 0 && (rgba[o] >= 20 || rgba[o + 1] >= 20 || rgba[o + 2] >= 20)) lit++
  }
  return lit / sampled < 0.02
}

export const SWIPE_MIN_PX = 50
export const TAP_MAX_PX = 10
export const PINCH_COOLDOWN_MS = 300

const ZOOM_EPS = 0.01
const normScale = s => (Number.isFinite(s) && s > 0 ? s : 1)
const isZoomed = s => Math.abs(s - 1) > ZOOM_EPS
const eventScaled = e => typeof e?.scale === 'number' && Number.isFinite(e.scale) && Math.abs(e.scale - 1) > ZOOM_EPS

// Recognizes single-finger viewer taps/swipes while ignoring multi-touch pinches, zoomed pans,
// Safari gesture* sequences, and post-pinch single-finger drift within the cooldown window.
export function createViewerGestures({
  swipeMin = SWIPE_MIN_PX,
  tapMax = TAP_MAX_PX,
  pinchCooldownMs = PINCH_COOLDOWN_MS,
} = {}) {
  let start = null
  let multi = false
  let gesturing = false
  let lastPinchAt = -Infinity
  let lastScale = 1

  const markPinch = now => {
    start = null
    multi = true
    lastPinchAt = now
  }

  return {
    onTouchStart(e, { onFoot = false, onButton = false, scale = 1, now = Date.now() } = {}) {
      const curScale = normScale(scale)
      lastScale = curScale
      const touches = e?.touches ?? []
      const changed = e?.changedTouches ?? []
      if (gesturing || touches.length !== 1 || changed.length !== 1 || eventScaled(e)) {
        markPinch(now)
        return
      }
      multi = false
      const t = changed[0]
      start = { id: t.identifier, x: t.clientX, y: t.clientY, onFoot, onButton, scale: curScale }
    },
    onTouchMove(e, { scale = 1, now = Date.now() } = {}) {
      const curScale = normScale(scale)
      const touches = e?.touches ?? []
      if (
        touches.length > 1 ||
        gesturing ||
        eventScaled(e) ||
        (start && Math.abs(curScale - start.scale) > ZOOM_EPS) ||
        curScale < 1 - ZOOM_EPS
      ) {
        markPinch(now)
      }
      lastScale = curScale
    },
    onTouchEnd(e, { onFoot = false, onButton = false, scale = 1, now = Date.now() } = {}) {
      const curScale = normScale(scale)
      const touches = e?.touches ?? []
      const changed = e?.changedTouches ?? []
      const prev = start
      const wasBlocked = multi || gesturing || eventScaled(e)
      if (wasBlocked || touches.length > 0 || changed.length !== 1) {
        start = null
        multi = touches.length > 0
        lastPinchAt = now
        lastScale = curScale
        return null
      }
      start = null
      multi = false
      lastScale = curScale
      if (!prev) return null
      const t = Array.from(changed).find(c => c.identifier === prev.id)
      if (!t) return null
      const dx = t.clientX - prev.x
      const dy = t.clientY - prev.y
      if (onFoot || prev.onFoot) return { type: 'keep-chrome' }
      const scaleChanged = Math.abs(curScale - prev.scale) > ZOOM_EPS
      const zoomed = isZoomed(prev.scale) || isZoomed(curScale) || scaleChanged
      if (scaleChanged) lastPinchAt = now
      if (
        !zoomed &&
        !prev.onButton &&
        (now - lastPinchAt) >= pinchCooldownMs &&
        Math.abs(dx) >= swipeMin &&
        Math.abs(dx) > Math.abs(dy)
      ) {
        return { type: 'swipe', dir: dx < 0 ? 1 : -1 }
      }
      if (!onButton && !prev.onButton && Math.hypot(dx, dy) <= tapMax) {
        return { type: 'toggle-chrome' }
      }
      return null
    },
    onTouchCancel(e, { now = Date.now() } = {}) {
      const touches = e?.touches ?? []
      if (multi || gesturing || touches.length > 0) lastPinchAt = now
      start = null
      multi = touches.length > 0
    },
    onGestureStart({ now = Date.now() } = {}) {
      gesturing = true
      markPinch(now)
    },
    onGestureChange({ now = Date.now() } = {}) {
      gesturing = true
      markPinch(now)
    },
    onGestureEnd({ now = Date.now() } = {}) {
      gesturing = false
      start = null
      lastPinchAt = now
    },
    onViewportScale(scale, now = Date.now()) {
      const curScale = normScale(scale)
      if (Math.abs(curScale - lastScale) > ZOOM_EPS || isZoomed(curScale)) markPinch(now)
      lastScale = curScale
    },
    reset(scale = 1) {
      start = null
      multi = false
      gesturing = false
      lastPinchAt = -Infinity
      lastScale = normScale(scale)
    },
  }
}


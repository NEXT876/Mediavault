import { createCipheriv } from 'node:crypto'
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { File as MegaFile, MutableFile, encrypt } from './vendor/megajs-1.3.9.mjs'
import { upload } from './mega.js'
import { fingerprint, fingerprintFile } from './logic.js'

test('fingerprintFile reads only samples and matches fingerprint', async () => {
  for (const size of [10, 5000, 300000]) {
    const bytes = Uint8Array.from({ length: size }, (_, i) => (i * 7 + (i >> 9)) & 255)
    assert.equal(await fingerprintFile(new Blob([bytes]), 1795819792), fingerprint(bytes, 1795819792))
  }
})

// A MEGA folder whose server side only collects the uploaded chunks.
function fakeFolder(size) {
  const received = []
  const api = {
    request(req, cb) { cb(null, req.a === 'u' ? { p: 'https://up' } : { f: [{}] }) },
    async fetch(url, { body }) {
      received.push([Number(url.split('/').pop()), Buffer.from(body)])
      const total = received.reduce((n, [, b]) => n + b.length, 0)
      return { status: 200, arrayBuffer: async () => (total === size ? Buffer.from('handle') : new ArrayBuffer(0)) }
    },
  }
  const target = Object.create(MutableFile.prototype)
  Object.assign(target, {
    directory: true, name: 'goon', children: [], api,
    storage: { aes: { encryptECB() {} }, shareKeys: {}, _importFile: () => ({ nodeId: 'new', name: 'v.mov' }), emit() {} },
  })
  const cipher = () => Buffer.concat(received.sort((a, b) => a[0] - b[0]).map(([, b]) => b))
  return { folder: target, cipher }
}

test('a large video is uploaded in pieces, byte for byte', async () => {
  const size = 3.5 * (1 << 20) + 123 // several 1 MB pieces plus a rest
  const bytes = Uint8Array.from({ length: size }, (_, i) => (i * 31) & 255)
  const file = new File([bytes], 'v.mov', { lastModified: 1e12 })
  file.arrayBuffer = () => { throw new Error('the whole file must not be read at once') }
  const { folder, cipher } = fakeFolder(size)
  const key = new Uint8Array(24).fill(5)
  const realUpload = MutableFile.prototype.upload
  let progress = 0
  MutableFile.prototype.upload = function (opt, ...rest) { opt.key = key; return realUpload.call(this, opt, ...rest) }
  try {
    const node = await upload(folder, file, l => { progress = l })
    assert.equal(node.nodeId, 'new')
  } finally {
    MutableFile.prototype.upload = realUpload
  }
  const expected = await new Promise(res => {
    const parts = [], enc = encrypt(Buffer.from(key))
    enc.on('data', d => parts.push(d)).on('end', () => res(Buffer.concat(parts)))
    enc.end(Buffer.from(bytes))
  })
  assert.equal(progress, size)
  assert.ok(cipher().equals(expected))
})

function makeEncryptedHelper(keySeed = 7) {
  const aesKey = Buffer.alloc(16, keySeed)
  const nonce = Buffer.alloc(8, keySeed + 1)
  const mac = Buffer.alloc(8, keySeed + 2)
  const nodeKey = Buffer.alloc(32)
  for (let i = 0; i < 8; i++) nodeKey[i] = aesKey[i] ^ nonce[i]
  for (let i = 8; i < 16; i++) nodeKey[i] = aesKey[i] ^ mac[i - 8]
  nonce.copy(nodeKey, 16)
  mac.copy(nodeKey, 24)
  const plainSlice = (a, b) => {
    const buf = Buffer.allocUnsafe(b - a + 1)
    for (let i = 0; i < buf.length; i++) {
      const p = a + i
      buf[i] = (p * 13 + (p >> 12)) & 255
    }
    return buf
  }
  const cipherSlice = (a, b) => {
    const align = a - (a % 16)
    const iv = Buffer.alloc(16)
    nonce.copy(iv, 0)
    iv.writeBigUInt64BE(BigInt(align / 16), 8)
    const cipher = createCipheriv('aes-128-ctr', aesKey, iv)
    const out = cipher.update(plainSlice(align, b))
    return out.subarray(a - align)
  }
  return { nodeKey, plainSlice, cipherSlice }
}

test('a range of a video is downloaded and decrypted through WebCrypto AES-CTR', async () => {
  const { downloadRange } = await import('./mega.js')
  const total = 1_300_000
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(3)
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'n', size: total,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: total }) },
      async fetch(url) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        return new Response(cipherSlice(a, b))
      },
    },
  })
  for (const [s, e] of [[0, 0], [0, 1], [17, 4111], [4990, 4999], [17, 1_200_016]]) {
    assert.ok(Buffer.from(await downloadRange(node, s, e)).equals(plainSlice(s, e)), `${s}-${e}`)
  }
})

test('streaming prefetches multiple blocks ahead over parallel connections', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK } = await import('./mega.js')
  const size = 5 * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(7)
  const fetched = []
  let open = 0, mostOpen = 0
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'big', name: 'v.mov', size,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: size }) },
      async fetch(url) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        fetched.push(a)
        mostOpen = Math.max(mostOpen, ++open)
        await new Promise(r => setTimeout(r, 2))
        open--
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    const answer = range => new Promise(resolve => answerRange({ id: 'big', range }, { postMessage: resolve }))
    const first = await answer('bytes=0-')
    assert.ok(Buffer.from(first.bytes).equals(plainSlice(first.start, first.end)))
    for (let i = 0; i < 50 && !fetched.some(a => a >= 2 * STREAM_BLOCK); i++) await new Promise(r => setTimeout(r, 10))
    assert.ok(fetched.some(a => a >= STREAM_BLOCK))
    assert.ok(fetched.some(a => a >= 2 * STREAM_BLOCK))
    const second = await answer(`bytes=${first.end + 1}-`)
    assert.ok(Buffer.from(second.bytes).equals(plainSlice(second.start, second.end)))
    assert.equal(fetched.filter(a => a === STREAM_BLOCK).length, 1)
    assert.ok(mostOpen > 1, 'pieces load over several connections at once')
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('Safari range pattern hits cache, isolates transferred buffers, and crosses blocks cleanly', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK } = await import('./mega.js')
  const size = 3 * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(11)
  const fetched = []
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'safari', name: 'clip.mov', size,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: size }) },
      async fetch(url) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        fetched.push([a, b])
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    const answer = async range => {
      const res = await new Promise(resolve => answerRange({ id: 'safari', range }, { postMessage: resolve }))
      const copy = Buffer.from(res.bytes)
      // Simulate MessageChannel buffer transfer: cached blocks must never share this buffer.
      structuredClone(res.bytes, { transfer: [res.bytes.buffer] })
      return { ...res, copy }
    }
    const probe = await answer('bytes=0-1')
    assert.ok(probe.copy.equals(plainSlice(0, 1)))
    for (const [s, e] of [[0, 65535], [65536, 131071], [131072, STREAM_BLOCK - 1]]) {
      const r = await answer(`bytes=${s}-${e}`)
      assert.ok(r.copy.equals(plainSlice(s, e)), `${s}-${e}`)
    }
    const cross = await answer(`bytes=${STREAM_BLOCK - 100}-${STREAM_BLOCK + 100}`)
    assert.ok(cross.copy.equals(plainSlice(STREAM_BLOCK - 100, STREAM_BLOCK + 100)))
    const replay = await answer('bytes=0-65535')
    assert.ok(replay.copy.equals(plainSlice(0, 65535)))
    assert.equal(fetched.filter(([a]) => a === (1 << 20)).length, 1)
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('open-ended ranges coalesce contiguous cached blocks up to STREAM_SERVE_MAX', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK, STREAM_SERVE_MAX } = await import('./mega.js')
  const size = 6 * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(31)
  let fetches = 0
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'coal', name: 'fast.mov', size,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: size }) },
      async fetch(url) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        fetches++
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    // Wait until all 6 blocks (2 x 1 MiB sub-chunks each) have been fetched and decrypted.
    for (let i = 0; i < 100 && fetches < 12; i++) await new Promise(r => setTimeout(r, 10))
    await new Promise(r => setTimeout(r, 30))
    const answer = range => new Promise(resolve => answerRange({ id: 'coal', range }, { postMessage: resolve }))
    const res = await answer('bytes=0-')
    assert.equal(res.bytes.byteLength, STREAM_SERVE_MAX)
    assert.equal(res.fullEnd, size - 1)
    assert.ok(Buffer.from(res.bytes).equals(plainSlice(0, STREAM_SERVE_MAX - 1)))
    // Pull the remaining bytes continuously up to fullEnd (as sw.js's ReadableStream does).
    const chunks = [Buffer.from(res.bytes)]
    let pos = res.end + 1
    while (pos <= res.fullEnd) {
      const next = await answer(`bytes=${pos}-${res.fullEnd}`)
      chunks.push(Buffer.from(next.bytes))
      pos = next.end + 1
    }
    assert.ok(Buffer.concat(chunks).equals(plainSlice(0, size - 1)))
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('stream caches MEGA download URL and refreshes once on 403', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK, STREAM_AHEAD } = await import('./mega.js')
  const size = (STREAM_AHEAD + 4) * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(19)
  let urlRequests = 0
  let expireOnce = false
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'url', name: 'u.mp4', size,
    api: {
      request(req, cb) {
        urlRequests++
        cb(null, { g: urlRequests === 1 ? 'https://dl1' : 'https://dl2', s: size })
      },
      async fetch(url) {
        if (expireOnce && url.startsWith('https://dl1/')) return new Response(null, { status: 403 })
        const [a, b] = url.split('/').pop().split('-').map(Number)
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    const answer = range => new Promise(resolve => answerRange({ id: 'url', range }, { postMessage: resolve }))
    const b0 = await answer('bytes=0-')
    assert.ok(Buffer.from(b0.bytes).equals(plainSlice(b0.start, b0.end)))
    const b1 = await answer(`bytes=${STREAM_BLOCK}-`)
    assert.ok(Buffer.from(b1.bytes).equals(plainSlice(b1.start, b1.end)))
    assert.equal(urlRequests, 1)
    expireOnce = true
    const far = (STREAM_AHEAD + 1) * STREAM_BLOCK
    const bFar = await answer(`bytes=${far}-`)
    assert.ok(Buffer.from(bFar.bytes).equals(plainSlice(bFar.start, bFar.end)))
    assert.equal(urlRequests, 2)
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('streamUrl warms up the tail block (.mov moov) and tail reads do not cancel start prefetches', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK, STREAM_AHEAD } = await import('./mega.js')
  const totalBlocks = STREAM_AHEAD + 6
  const size = totalBlocks * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(29)
  const fetched = []
  const aborted = []
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'mov', name: 'iphone.mov', size,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: size }) },
      async fetch(url, opts) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        fetched.push(a)
        await new Promise((resolve, reject) => {
          const onAbort = () => { clearTimeout(t); aborted.push(a); reject(new DOMException('Aborted', 'AbortError')) }
          const t = setTimeout(() => { opts?.signal?.removeEventListener('abort', onAbort); resolve() }, 5)
          opts?.signal?.addEventListener('abort', onAbort, { once: true })
        })
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    const tailStart = (totalBlocks - 1) * STREAM_BLOCK
    for (let i = 0; i < 40 && !fetched.some(a => a >= tailStart); i++) await new Promise(r => setTimeout(r, 5))
    assert.ok(fetched.some(a => a >= tailStart), 'tail block warmed up before first range request')
    const answer = range => new Promise(resolve => answerRange({ id: 'mov', range }, { postMessage: resolve }))
    // Simulate Safari reading header, jumping to EOF moov, then returning to start of mdat.
    const head = await answer('bytes=0-65535')
    assert.ok(Buffer.from(head.bytes).equals(plainSlice(0, 65535)))
    const moov = await answer(`bytes=${size - 65536}-${size - 1}`)
    assert.ok(Buffer.from(moov.bytes).equals(plainSlice(size - 65536, size - 1)))
    assert.equal(aborted.length, 0, 'tail moov read must not abort start prefetches')
    const play = await answer(`bytes=48-${STREAM_BLOCK - 1}`)
    assert.ok(Buffer.from(play.bytes).equals(plainSlice(48, STREAM_BLOCK - 1)))
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('seek aborts stale prefetches, LRU bounds memory, and stopStream aborts active fetches', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK, STREAM_MAX_BLOCKS } = await import('./mega.js')
  const totalBlocks = STREAM_MAX_BLOCKS + 10
  const size = totalBlocks * STREAM_BLOCK
  const { nodeKey, plainSlice, cipherSlice } = makeEncryptedHelper(23)
  let delayMs = 0
  const abortedOffsets = []
  const fetchedOffsets = []
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: nodeKey, nodeId: 'seek', name: 'long.mp4', size,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: size }) },
      async fetch(url, opts) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        fetchedOffsets.push(a)
        if (delayMs > 0) {
          await new Promise((resolve, reject) => {
            const onAbort = () => { clearTimeout(t); abortedOffsets.push(a); reject(new DOMException('Aborted', 'AbortError')) }
            const t = setTimeout(() => { opts?.signal?.removeEventListener('abort', onAbort); resolve() }, delayMs)
            opts?.signal?.addEventListener('abort', onAbort, { once: true })
          })
        }
        return new Response(cipherSlice(a, b))
      },
    },
  })
  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(node))
    const answer = range => new Promise(resolve => answerRange({ id: 'seek', range }, { postMessage: resolve }))
    // 1. Seek cancels stale in-flight prefetch.
    const r0 = await answer('bytes=0-')
    assert.ok(Buffer.from(r0.bytes).equals(plainSlice(r0.start, r0.end)))
    delayMs = 80
    await new Promise(r => setTimeout(r, 10)) // let slow prefetch start on block 1..2
    const farBlock = STREAM_MAX_BLOCKS + 4
    const rFar = await answer(`bytes=${farBlock * STREAM_BLOCK}-${farBlock * STREAM_BLOCK + 1023}`)
    assert.ok(Buffer.from(rFar.bytes).equals(plainSlice(rFar.start, rFar.end)))
    assert.ok(abortedOffsets.some(a => a >= STREAM_BLOCK && a < farBlock * STREAM_BLOCK), 'stale prefetch aborted on seek')

    // 2. LRU caps cached blocks to STREAM_MAX_BLOCKS: reading > STREAM_MAX_BLOCKS evicts block 0.
    delayMs = 0
    for (let i = 0; i <= STREAM_MAX_BLOCKS + 1; i++) {
      const off = i * STREAM_BLOCK
      const r = await answer(`bytes=${off}-${off + 63}`)
      assert.ok(Buffer.from(r.bytes).equals(plainSlice(r.start, r.end)))
    }
    const beforeReRead = fetchedOffsets.filter(a => a === 0).length
    const rEvicted = await answer('bytes=0-63')
    assert.ok(Buffer.from(rEvicted.bytes).equals(plainSlice(0, 63)))
    assert.equal(fetchedOffsets.filter(a => a === 0).length, beforeReRead + 1, 'evicted oldest block is re-fetched')

    // 3. stopStream() aborts in-flight prefetch.
    abortedOffsets.length = 0
    delayMs = 100
    const nextIdx = STREAM_MAX_BLOCKS + 3
    await answer(`bytes=${nextIdx * STREAM_BLOCK}-${nextIdx * STREAM_BLOCK + 63}`)
    await new Promise(r => setTimeout(r, 10))
    stopStream()
    assert.ok(abortedOffsets.length > 0, 'stopStream aborts in-flight prefetch')
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

function mockCaches(initial = {}) {
  const stores = new Map(Object.entries(initial).map(([name, entries]) => [name, new Map(Object.entries(entries))]))
  return {
    stores,
    api: {
      async open(name) {
        if (!stores.has(name)) stores.set(name, new Map())
        const map = stores.get(name)
        return {
          async match(k) { return map.get(k) },
          async put(k, resp) { map.set(k, resp) },
          async delete(k) { return map.delete(k) },
        }
      },
      async delete(name) { return stores.delete(name) },
    },
  }
}

test('cachedThumb returns null when Cache Storage is missing or throws', async () => {
  const { cachedThumb } = await import('./mega.js')
  const origCaches = Object.getOwnPropertyDescriptor(globalThis, 'caches')
  try {
    delete globalThis.caches
    assert.equal(await cachedThumb({ nodeId: 'v1', name: 'clip.mp4' }), null)
    Object.defineProperty(globalThis, 'caches', {
      value: { open: () => Promise.reject(new DOMException('Quota', 'QuotaExceededError')) },
      configurable: true,
    })
    assert.equal(await cachedThumb({ nodeId: 'v1', name: 'clip.mp4' }), null)
  } finally {
    if (origCaches) Object.defineProperty(globalThis, 'caches', origCaches)
    else delete globalThis.caches
  }
})

test('exportThumb skips 0-byte files and caches non-empty WebP previews', async () => {
  const { exportThumb } = await import('./mega.js')
  const origCaches = Object.getOwnPropertyDescriptor(globalThis, 'caches')
  const { stores, api } = mockCaches()
  Object.defineProperty(globalThis, 'caches', { value: api, configurable: true })
  try {
    const emptyFile = { name: 'empty.webp', directory: false, async downloadBuffer() { return new Uint8Array(0) } }
    const goodFile = { name: 'good.webp', directory: false, async downloadBuffer() { return new Uint8Array([1, 2, 3, 4]) } }
    const dataDir = { children: [{ name: 'thumbs', directory: true, children: [emptyFile, goodFile] }] }
    const node = { nodeId: 'n1', name: 'clip.mp4' }

    assert.equal(await exportThumb(dataDir, 'empty.webp', node), null)
    assert.equal(stores.get('mv-thumbs')?.has('./p/n1') ?? false, false)

    const blob = await exportThumb(dataDir, 'good.webp', node)
    assert.ok(blob instanceof Blob)
    assert.equal(blob.type, 'image/webp')
    assert.equal(blob.size, 4)
    assert.equal(stores.get('mv-thumbs')?.has('./p/n1'), true)
  } finally {
    if (origCaches) Object.defineProperty(globalThis, 'caches', origCaches)
    else delete globalThis.caches
  }
})

test('makeThumb rejects blank video frames and separates video cache keys from images', async () => {
  const { makeThumb, cachedThumb } = await import('./mega.js')
  const origCaches = Object.getOwnPropertyDescriptor(globalThis, 'caches')
  const origDocument = Object.getOwnPropertyDescriptor(globalThis, 'document')
  const origBitmap = Object.getOwnPropertyDescriptor(globalThis, 'createImageBitmap')
  const origCreateUrl = URL.createObjectURL
  const origRevokeUrl = URL.revokeObjectURL
  const { stores, api } = mockCaches({ 'mv-thumbs': { './t/vid1': new Response(new Blob(['stale'])) } })
  let frameRgba = new Uint8ClampedArray(100 * 100 * 4) // all black/blank
  Object.defineProperty(globalThis, 'caches', { value: api, configurable: true })
  URL.createObjectURL = () => 'blob:mock'
  URL.revokeObjectURL = () => {}
  Object.defineProperty(globalThis, 'createImageBitmap', {
    value: async () => ({ width: 100, height: 100, close() {} }),
    configurable: true,
  })
  Object.defineProperty(globalThis, 'document', {
    value: {
      createElement(tag) {
        if (tag === 'video') {
          const v = {
            videoWidth: 100, videoHeight: 100, duration: 10, currentTime: 0, readyState: 4,
            play: () => Promise.resolve(), pause() {}, removeAttribute() {}, load() {},
          }
          Object.defineProperty(v, 'src', {
            set(val) { if (val) queueMicrotask(() => v.onloadedmetadata?.()) },
          })
          Object.defineProperty(v, 'currentTime', {
            get() { return this._t ?? 0 },
            set(val) { this._t = val; queueMicrotask(() => v.onseeked?.()) },
          })
          return v
        }
        return {
          width: 0, height: 0,
          getContext() {
            return { drawImage() {}, getImageData: () => ({ data: frameRgba }) }
          },
          toBlob(cb, type) { cb(new Blob(['thumb'], { type })) },
        }
      },
    },
    configurable: true,
  })
  try {
    const vid = { nodeId: 'vid1', name: 'clip.mov' }
    // Stale ./t/ entry is ignored for videos.
    assert.equal(await cachedThumb(vid), null)

    // Blank video frame throws and is not cached.
    await assert.rejects(() => makeThumb(vid, new Blob(['v'])), /blank/)
    assert.equal(stores.get('mv-thumbs').has('./v/vid1'), false)

    // Non-blank video frame succeeds and caches under ./v/.
    frameRgba = new Uint8ClampedArray(100 * 100 * 4).fill(200)
    const okThumb = await makeThumb(vid, new Blob(['v']))
    assert.ok(okThumb instanceof Blob)
    assert.equal(stores.get('mv-thumbs').has('./v/vid1'), true)
    assert.ok((await cachedThumb(vid)) instanceof Blob)

    // Images (including dark images) keep using ./t/ and bypass blank rejection.
    frameRgba = new Uint8ClampedArray(100 * 100 * 4)
    const img = { nodeId: 'img1', name: 'dark.png' }
    assert.ok((await makeThumb(img, new Blob(['p']))) instanceof Blob)
    assert.equal(stores.get('mv-thumbs').has('./t/img1'), true)
  } finally {
    if (origCaches) Object.defineProperty(globalThis, 'caches', origCaches)
    else delete globalThis.caches
    if (origDocument) Object.defineProperty(globalThis, 'document', origDocument)
    else delete globalThis.document
    if (origBitmap) Object.defineProperty(globalThis, 'createImageBitmap', origBitmap)
    else delete globalThis.createImageBitmap
    URL.createObjectURL = origCreateUrl
    URL.revokeObjectURL = origRevokeUrl
  }
})

test('loadExport parses valid phone.json and returns null on invalid JSON or download error', async () => {
  const { loadExport } = await import('./mega.js')
  const ok = { async downloadBuffer() { return new TextEncoder().encode('{"version":1,"items":{}}') } }
  const badJson = { async downloadBuffer() { return new TextEncoder().encode('{broken') } }
  const fail = { async downloadBuffer() { throw new Error('EAGAIN') } }
  assert.deepEqual(await loadExport(ok), { version: 1, items: {} })
  assert.equal(await loadExport(badJson), null)
  assert.equal(await loadExport(fail), null)
})

test('stopStream rejects late range requests and prevents old video from hijacking active stream', async () => {
  const { answerRange, streamUrl, stopStream, STREAM_BLOCK } = await import('./mega.js')
  const { nodeKey, cipherSlice } = makeEncryptedHelper(31)
  const size = 2 * STREAM_BLOCK
  let fetchedB = 0
  const makeNode = (id, onFetch) => Object.assign(Object.create(MegaFile.prototype), {
    key: nodeKey, nodeId: id, name: `${id}.mp4`, size,
    api: {
      request(_req, cb) { cb(null, { g: `https://dl/${id}`, s: size }) },
      async fetch(url) {
        onFetch?.()
        const [a, b] = url.split('/').pop().split('-').map(Number)
        return new Response(cipherSlice(a, b))
      },
    },
  })
  const nodeA = makeNode('vidA')
  const nodeB = makeNode('vidB', () => { fetchedB++ })
  const answer = (id, range) => new Promise(resolve => answerRange({ id, range }, { postMessage: resolve }))

  Object.defineProperty(globalThis.navigator, 'serviceWorker', { value: { controller: {} }, configurable: true })
  try {
    assert.ok(streamUrl(nodeA))
    stopStream()
    assert.deepEqual(await answer('vidA', 'bytes=0-63'), { error: 'unknown' })

    assert.ok(streamUrl(nodeA))
    assert.ok(streamUrl(nodeB))
    assert.deepEqual(await answer('vidA', 'bytes=0-63'), { error: 'unknown' })
    const resB = await answer('vidB', 'bytes=0-63')
    assert.equal(resB.bytes.byteLength, 64)
    assert.ok(fetchedB > 0)
  } finally {
    stopStream()
    delete globalThis.navigator.serviceWorker
  }
})

test('failed upload stops writeChunks cleanly without leaving dangling rejections', async () => {
  const bytes = new Uint8Array(2 * (1 << 20))
  const file = new File([bytes], 'v.mp4', { lastModified: 1e12 })
  const listeners = new Map()
  let ended = false
  const stream = {
    write() { return false }, // force backpressure drain wait
    once(ev, fn) { listeners.set(ev, fn) },
    off(ev, fn) { if (listeners.get(ev) === fn) listeners.delete(ev) },
    removeListener(ev, fn) { this.off(ev, fn) },
    end() { ended = true },
    on(ev, fn) { listeners.set(ev, fn) },
    complete: Promise.reject(new Error('network down')),
  }
  const folder = {
    children: [],
    upload() { return stream },
  }
  await assert.rejects(() => upload(folder, file), /network down/)
  assert.equal(ended, false)
  assert.equal(listeners.has('drain'), false)
})

test('findLibrary scans duplicate _MediaVault folders and picks newest phone.json', async () => {
  const { findLibrary } = await import('./mega.js')
  const oldExport = { name: 'phone.json', directory: false, timestamp: 100 }
  const newestExport = { name: 'phone.json', directory: false, timestamp: 300 }
  const noTsExport = { name: 'phone.json', directory: false }
  const dir1 = { name: '_MediaVault', directory: true, children: [noTsExport, oldExport] }
  const dir2 = { name: '_MediaVault', directory: true, children: [newestExport] }
  const root = { name: 'Lib', directory: true, children: [dir1, dir2], parent: null }
  const sub = { name: 'Sub', directory: true, children: [], parent: root }

  const found = findLibrary(sub)
  assert.equal(found?.root, root)
  assert.equal(found?.dataDir, dir2)
  assert.equal(found?.exportNode, newestExport)
})

test('loadExport supports WebCrypto fast path, timeout abort, non-object JSON rejection, and fast-fail fallback', async () => {
  const { loadExport } = await import('./mega.js')
  const payload = Buffer.from('{"version":1,"theme":"neon","items":{"a.jpg":{"score":80}}}')
  const { nodeKey, cipherSlice } = makeEncryptedHelper(17)
  // Encrypt payload using AES-CTR matching makeEncryptedHelper by XORing plaintext with keystream.
  const keystream = Buffer.from(cipherSlice(0, payload.length - 1))
  const plainZero = makeEncryptedHelper(17).plainSlice(0, payload.length - 1)
  const encrypted = Buffer.alloc(payload.length)
  for (let i = 0; i < payload.length; i++) encrypted[i] = payload[i] ^ (keystream[i] ^ plainZero[i])

  const fastNode = Object.assign(Object.create(MegaFile.prototype), {
    key: nodeKey,
    nodeId: 'exp1',
    size: payload.length,
    api: {
      request(_req, cb) { cb(null, { g: 'https://dl/exp1', s: payload.length }) },
      async fetch() { return new Response(encrypted) },
    },
  })
  assert.deepEqual(await loadExport(fastNode), { version: 1, theme: 'neon', items: { 'a.jpg': { score: 80 } } })

  // Non-object JSON values are rejected.
  const arrayNode = { async downloadBuffer() { return new TextEncoder().encode('[1,2]') } }
  const nullNode = { async downloadBuffer() { return new TextEncoder().encode('null') } }
  assert.equal(await loadExport(arrayNode), null)
  assert.equal(await loadExport(nullNode), null)

  // downloadBuffer fallback receives a non-delaying handleRetries function.
  let seenOpts
  const fallbackNode = {
    async downloadBuffer(opts) {
      seenOpts = opts
      return new TextEncoder().encode('{"version":1}')
    },
  }
  assert.deepEqual(await loadExport(fallbackNode), { version: 1 })
  assert.equal(typeof seenOpts?.handleRetries, 'function')
  let retryErr
  seenOpts.handleRetries(1, new Error('fail-fast'), e => { retryErr = e })
  assert.equal(retryErr?.message, 'fail-fast')

  // Timeout aborts cleanly without hanging.
  const hangingNode = { downloadBuffer() { return new Promise(() => {}) } }
  assert.equal(await loadExport(hangingNode, { timeoutMs: 25 }), null)
})

test('cachedExport and saveCachedExport round-trip via Cache Storage and handle missing or corrupt cache', async () => {
  const { cachedExport, saveCachedExport } = await import('./mega.js')
  const origCaches = Object.getOwnPropertyDescriptor(globalThis, 'caches')
  try {
    delete globalThis.caches
    assert.equal(await cachedExport('rootA'), null)

    const { stores, api } = mockCaches()
    Object.defineProperty(globalThis, 'caches', { value: api, configurable: true })
    const data = { version: 1, theme: 'dark', items: { 'x.jpg': { score: 77 } } }
    await saveCachedExport('rootA', data)
    assert.deepEqual(await cachedExport('rootA'), data)

    stores.get('mv-files').set('./e/rootA', new Response('{corrupt'))
    assert.equal(await cachedExport('rootA'), null)
  } finally {
    if (origCaches) Object.defineProperty(globalThis, 'caches', origCaches)
    else delete globalThis.caches
  }
})


test('getFile with keep: false leaves the full file out of the cache', async () => {
  const { getFile } = await import('./mega.js')
  const origCaches = Object.getOwnPropertyDescriptor(globalThis, 'caches')
  const { stores, api } = mockCaches()
  Object.defineProperty(globalThis, 'caches', { value: api, configurable: true })
  const node = {
    nodeId: 'g1', name: 'a.png',
    download() {
      const on = {}
      queueMicrotask(() => { on.data(new Uint8Array([1])); on.end() })
      return { on: (k, f) => { on[k] = f } }
    },
  }
  try {
    assert.equal((await getFile(node, undefined, undefined, { keep: false })).size, 1)
    assert.equal(stores.get('mv-files')?.size ?? 0, 0)
    await getFile(node)
    assert.equal(stores.get('mv-files').size, 1)
  } finally {
    if (origCaches) Object.defineProperty(globalThis, 'caches', origCaches)
    else delete globalThis.caches
  }
})

test('a cancelled upload stops sending and creates no file', async () => {
  const size = 8 * (1 << 20)
  const { folder, cipher } = fakeFolder(size)
  const ctrl = new AbortController()
  const running = upload(folder, new File([new Uint8Array(size)], 'v.mov'), () => ctrl.abort(), new Set(), ctrl.signal)
  await assert.rejects(running, { name: 'AbortError' })
  await new Promise(r => setTimeout(r, 200))
  assert.ok(cipher().length < size)
})

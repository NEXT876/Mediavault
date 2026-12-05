import { test } from 'node:test'
import assert from 'node:assert/strict'
import { File as MegaFile, MutableFile, encrypt } from './vendor/megajs-1.3.9.mjs'
import { upload } from './mega.js'
import { UPLOAD_FOLDER, fingerprint, fingerprintFile } from './logic.js'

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
    directory: true, name: UPLOAD_FOLDER, children: [], api,
    storage: { aes: { encryptECB() {} }, shareKeys: {}, _importFile: () => ({ nodeId: 'new', name: 'v.mov' }), emit() {} },
  })
  const cipher = () => Buffer.concat(received.sort((a, b) => a[0] - b[0]).map(([, b]) => b))
  return { folder: { children: [target] }, cipher }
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

test('a range of a video is downloaded and decrypted through megajs', async () => {
  const { downloadRange } = await import('./mega.js')
  const plain = Buffer.from(Uint8Array.from({ length: 5000 }, (_, i) => (i * 13) & 255))
  const key = Buffer.alloc(24, 3)
  const enc = encrypt(key)
  const cipher = await new Promise(res => {
    const parts = []
    enc.on('data', d => parts.push(d)).on('end', () => res(Buffer.concat(parts)))
    enc.end(plain)
  })
  const node = Object.create(MegaFile.prototype)
  Object.assign(node, {
    key: enc.key, nodeId: 'n', size: plain.length,
    api: {
      request(req, cb) { cb(null, { g: 'https://dl', s: plain.length }) },
      async fetch(url) {
        const [a, b] = url.split('/').pop().split('-').map(Number)
        const body = cipher.subarray(a, b + 1)
        return { status: 200, body: new Blob([body]).stream() }
      },
    },
  })
  for (const [s, e] of [[0, 1], [17, 4111], [4990, 4999]]) {
    assert.ok(Buffer.from(await downloadRange(node, s, e)).equals(plain.subarray(s, e + 1)), `${s}-${e}`)
  }
})

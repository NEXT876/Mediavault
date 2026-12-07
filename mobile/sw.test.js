import test from 'node:test'
import assert from 'node:assert/strict'
import fs from 'node:fs'
import vm from 'node:vm'
import { MessageChannel } from 'node:worker_threads'

const SW_CODE = fs.readFileSync(new URL('./sw.js', import.meta.url), 'utf8')

function loadSw({ clients = [], clientById = new Map(), fastTimeoutMs = null } = {}) {
  const listeners = new Map()
  const sandbox = {
    URL,
    Response,
    ReadableStream,
    MessageChannel,
    Error,
    Promise,
    decodeURIComponent,
    setTimeout: (fn, ms, ...args) =>
      setTimeout(fn, fastTimeoutMs !== null && ms >= 1000 ? fastTimeoutMs : ms, ...args),
    clearTimeout,
    self: null,
  }
  sandbox.self = {
    skipWaiting() {},
    addEventListener(type, fn) {
      listeners.set(type, fn)
    },
    clients: {
      claim: () => Promise.resolve(),
      get: async id => clientById.get(id),
      matchAll: async () => clients,
    },
  }
  vm.createContext(sandbox)
  vm.runInContext(SW_CODE, sandbox)

  const dispatchFetch = (url, headers = {}, clientId = '') => {
    let responsePromise = null
    const event = {
      clientId,
      request: {
        url,
        headers: { get: k => headers[k.toLowerCase()] ?? null },
      },
      respondWith(p) {
        responsePromise = p
      },
    }
    listeners.get('fetch')(event)
    return responsePromise
  }

  return { dispatchFetch }
}

test('sw: ignores non-stream URLs', () => {
  const { dispatchFetch } = loadSw()
  assert.equal(dispatchFetch('https://example.com/mobile/index.html'), null)
})

test('sw: serves single 206 chunk and continuous multi-chunk 206 stream', async () => {
  const client = {
    postMessage(msg, [port]) {
      if (msg.range === 'bytes=0-1') {
        port.postMessage({ start: 0, end: 1, fullEnd: 1, size: 10, type: 'video/mp4', bytes: new Uint8Array([1, 2]) })
      } else if (msg.range === 'bytes=0-') {
        port.postMessage({ start: 0, end: 2, fullEnd: 5, size: 6, type: 'video/mp4', bytes: new Uint8Array([10, 11, 12]) })
      } else if (msg.range === 'bytes=3-5') {
        port.postMessage({ start: 3, end: 5, fullEnd: 5, size: 6, type: 'video/mp4', bytes: new Uint8Array([13, 14, 15]) })
      }
      port.close()
    },
  }
  const { dispatchFetch } = loadSw({ clientById: new Map([['c1', client]]) })

  const single = await dispatchFetch('https://example.com/stream/n1/a.mp4', { range: 'bytes=0-1' }, 'c1')
  assert.equal(single.status, 206)
  assert.equal(single.headers.get('content-range'), 'bytes 0-1/10')
  assert.deepEqual(new Uint8Array(await single.arrayBuffer()), new Uint8Array([1, 2]))

  const multi = await dispatchFetch('https://example.com/stream/n1/a.mp4', { range: 'bytes=0-' }, 'c1')
  assert.equal(multi.status, 206)
  assert.equal(multi.headers.get('content-range'), 'bytes 0-5/6')
  assert.deepEqual(new Uint8Array(await multi.arrayBuffer()), new Uint8Array([10, 11, 12, 13, 14, 15]))
})

test('sw: returns 416 on invalid range and 404 when no client answers', async () => {
  const invalidClient = {
    postMessage(_msg, [port]) {
      port.postMessage({ invalid: true, size: 100 })
      port.close()
    },
  }
  const sw1 = loadSw({ clients: [invalidClient] })
  const r416 = await sw1.dispatchFetch('https://example.com/stream/n1/a.mp4', { range: 'bytes=999-' })
  assert.equal(r416.status, 416)
  assert.equal(r416.headers.get('content-range'), 'bytes */100')

  const sw2 = loadSw({ clients: [] })
  const r404 = await sw2.dispatchFetch('https://example.com/stream/n1/a.mp4')
  assert.equal(r404.status, 404)
})

test('sw: times out unresponsive client and falls back to next window', async () => {
  const hungClient = {
    postMessage(_msg, [port]) {
      port.close() // never sends a reply
    },
  }
  const workingClient = {
    postMessage(_msg, [port]) {
      port.postMessage({ start: 0, end: 1, fullEnd: 1, size: 2, type: 'video/mp4', bytes: new Uint8Array([7, 8]) })
      port.close()
    },
  }
  const { dispatchFetch } = loadSw({ clients: [hungClient, workingClient], fastTimeoutMs: 10 })
  const resp = await dispatchFetch('https://example.com/stream/n1/a.mp4', { range: 'bytes=0-1' })
  assert.equal(resp.status, 206)
  assert.deepEqual(new Uint8Array(await resp.arrayBuffer()), new Uint8Array([7, 8]))
})

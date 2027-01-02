import test from 'node:test'
import assert from 'node:assert/strict'
import { fingerprint } from './logic.js'

function setupEnv() {
  const storage = new Map()
  const listeners = new Map()
  globalThis.localStorage = {
    getItem: k => (storage.has(k) ? storage.get(k) : null),
    setItem: (k, v) => storage.set(k, String(v)),
    removeItem: k => storage.delete(k),
  }
  globalThis.document = {
    visibilityState: 'visible',
    addEventListener(type, fn) {
      if (!listeners.has(type)) listeners.set(type, [])
      listeners.get(type).push(fn)
    },
  }
  globalThis.addEventListener = (type, fn) => {
    if (!listeners.has(type)) listeners.set(type, [])
    listeners.get(type).push(fn)
  }
  return { storage, listeners }
}

const env = setupEnv()
const scores = await import('./scores.js')

function makeLib({ items = {}, applied = [], changeFiles = [], uploadImpl = null } = {}) {
  const root = { nodeId: 'root1', name: 'Bib' }
  const changesDir = {
    name: 'changes',
    directory: true,
    children: changeFiles.map(name => ({ name, directory: false })),
    upload(opts, body) {
      if (uploadImpl) return uploadImpl(opts, body, changesDir)
      changesDir.children.push({ name: opts.name, directory: false })
      return { complete: Promise.resolve({ nodeId: opts.name }) }
    },
  }
  const dataDir = {
    name: '_MediaVault',
    directory: true,
    children: [changesDir],
    mkdir: async () => changesDir,
  }
  return {
    root,
    dataDir,
    changesDir,
    export: { version: 1, items, applied },
  }
}

function makeFile(root, name) {
  return { nodeId: `id-${name}`, name, parent: root }
}

test('scores: activate, record, and item apply events and clamp values', () => {
  env.storage.clear()
  const lib = makeLib({
    items: { 'a.jpg': { title: 'Cat', type: 'image', score: 95, watched: 1, last_watched: 10, ratings: 2 } },
  })
  const node = makeFile(lib.root, 'a.jpg')
  const unknown = makeFile(lib.root, 'new.jpg')
  const changes = []
  scores.onChange(n => changes.push(n.name))
  scores.activate(lib)

  assert.equal(scores.title(node), 'Cat')
  assert.equal(scores.title(unknown), 'new')
  assert.equal(scores.item(unknown), null)

  scores.record(node, 'rate', 5)
  scores.record(node, 'set', 999)
  scores.record(node, 'set', NaN) // ignored
  scores.record(node, 'view')
  scores.record(unknown, 'rate', 5) // ignored

  const updated = scores.item(node)
  assert.equal(updated.score, 100)
  assert.equal(updated.watched, 3) // +1 from rate, +1 from view
  assert.equal(updated.ratings, 3)
  assert.deepEqual(changes, ['a.jpg', 'a.jpg', 'a.jpg'])
  scores.activate(null)
})

test('scores: flush reserves batch name, retries with same name on failure, and skips already-uploaded batch', async () => {
  env.storage.clear()
  let attempts = 0
  let failNext = true
  const seenNames = []
  const lib = makeLib({
    items: { 'a.jpg': { title: 'A', type: 'image', score: 50, watched: 0, last_watched: 0, ratings: 0 } },
    uploadImpl(opts, _body, changesDir) {
      attempts++
      seenNames.push(opts.name)
      if (failNext) {
        failNext = false
        return { complete: Promise.reject(new Error('offline')) }
      }
      changesDir.children.push({ name: opts.name, directory: false })
      return { complete: Promise.resolve({ nodeId: opts.name }) }
    },
  })
  const node = makeFile(lib.root, 'a.jpg')
  scores.activate(lib)
  scores.record(node, 'rate', 4)

  await scores.flush()
  assert.equal(attempts, 1)
  const sentBefore = JSON.parse(env.storage.get('mv-sent:root1'))
  assert.equal(sentBefore.length, 1)
  assert.equal(sentBefore[0].pending, true)

  // Retry uses the exact same reserved batch name.
  await scores.flush()
  assert.equal(attempts, 2)
  assert.equal(seenNames[0], seenNames[1])
  const sentAfter = JSON.parse(env.storage.get('mv-sent:root1'))
  assert.equal(sentAfter[0].pending, undefined)

  // Re-activating with the batch still pending locally, but already in changeNames, skips upload.
  const reservedName = sentAfter[0].name
  env.storage.set('mv-sent:root1', JSON.stringify([{ ...sentAfter[0], pending: true }]))
  scores.activate(lib)
  await scores.flush()
  assert.equal(attempts, 2)
  assert.equal(JSON.parse(env.storage.get('mv-sent:root1'))[0].name, reservedName)

  // Once applied in export, the sent batch is dropped.
  lib.export.applied = [reservedName]
  scores.activate(lib)
  assert.deepEqual(JSON.parse(env.storage.get('mv-sent:root1')), [])
  scores.activate(null)
})

test('fingerprint helper smoke for scores module compatibility', () => {
  assert.ok(fingerprint(new Uint8Array([1, 2, 3]), 1).length >= 22)
})

test('scores: cached activate overlays events without pruning mv-sent in localStorage', () => {
  env.storage.clear()
  const lib = makeLib({
    items: { 'a.jpg': { title: 'A', type: 'image', score: 50, watched: 0, last_watched: 0, ratings: 0 } },
    changeFiles: [], // stale dataDir missing batch file on disk/MEGA
  })
  const sentBefore = [{ name: 'b1.json', events: [{ path: 'a.jpg', kind: 'rate', value: 5, at: 100 }] }]
  env.storage.set('mv-sent:root1', JSON.stringify(sentBefore))
  env.storage.set('mv-queue:root1', JSON.stringify([{ path: 'a.jpg', kind: 'view', at: 200 }]))

  const node = makeFile(lib.root, 'a.jpg')
  scores.activate(lib, { cached: true })
  assert.equal(scores.item(node).score, 60)
  assert.equal(scores.item(node).watched, 2)
  assert.deepEqual(JSON.parse(env.storage.get('mv-sent:root1')), sentBefore)

  // Fresh activate without the batch in changeNames or applied prunes it normally.
  scores.activate(lib)
  assert.deepEqual(JSON.parse(env.storage.get('mv-sent:root1')), [])
  assert.equal(scores.item(node).score, 50)
  assert.equal(scores.item(node).watched, 1)
  scores.activate(null)
})


const items = keys => Object.fromEntries(keys.map(([k, score]) => [k, { title: k, type: 'image', score, watched: 0, last_watched: 0, ratings: 0 }]))

test('scores: flushAll waits for the running upload and sends what was rated meanwhile; unsent counts the rest', async () => {
  env.storage.clear()
  const plain = globalThis.localStorage
  // like the browser's: Object.keys lists the stored keys
  globalThis.localStorage = new Proxy(plain, {
    ownKeys: () => [...env.storage.keys()],
    getOwnPropertyDescriptor: () => ({ enumerable: true, configurable: true }),
  })
  let release, fail = false
  const sentKinds = []
  const lib = makeLib({
    items: items([['a.jpg', 50]]),
    uploadImpl(opts, body, dir) {
      sentKinds.push(JSON.parse(new TextDecoder().decode(body)).events.map(e => e.value))
      if (fail) return { complete: Promise.reject(new Error('offline')) }
      return { complete: new Promise(res => { release = () => { dir.children.push({ name: opts.name }); res({}) } }) }
    },
  })
  const node = makeFile(lib.root, 'a.jpg')
  try {
    scores.activate(lib)
    scores.record(node, 'rate', 5)
    const first = scores.flush()
    scores.record(node, 'rate', 4)
    const all = scores.flushAll()
    scores.activate(lib) // a reloaded export while uploading: the batch is not sent twice
    scores.flush()
    release()
    await first
    while (sentKinds.length < 2) await new Promise(r => setTimeout(r, 1))
    release()
    await all
    assert.deepEqual(sentKinds, [[5], [4]])
    assert.equal(scores.unsent(), 0)

    fail = true
    scores.record(node, 'rate', 3)
    await scores.flushAll()
    scores.record(node, 'rate', 2)
    env.storage.set('mv-queue:other', JSON.stringify([{ path: 'x', kind: 'view', at: 1 }]))
    scores.activate(null) // offline screen: no library loaded
    assert.equal(scores.unsent(), 3)
  } finally {
    scores.activate(null)
    globalThis.localStorage = plain
  }
})

test('scores: files differing only in case keep their own score and events', () => {
  env.storage.clear()
  const lib = makeLib({ items: items([['A.jpg', 90], ['a.jpg', 10]]) })
  const upper = makeFile(lib.root, 'A.jpg'), lower = makeFile(lib.root, 'a.jpg')
  scores.activate(lib)
  assert.equal(scores.item(upper).score, 90)
  scores.record(upper, 'rate', 5)
  assert.equal(scores.item(upper).score, 100)
  assert.equal(scores.item(lower).score, 10)
  scores.activate(null)
})

test('scores: undo takes back queued ratings, but not ones already in a batch', async () => {
  env.storage.clear()
  const lib = makeLib({
    items: { 'a.jpg': { title: 'A', type: 'image', score: 92, watched: 1, last_watched: 10, ratings: 0 } },
  })
  const node = makeFile(lib.root, 'a.jpg')
  scores.activate(lib)
  const kept = scores.record(node, 'rate', 1)
  const taken = [scores.record(node, 'rate', 1), scores.record(node, 'set', 5)]
  assert.equal(scores.item(node).score, 5)
  assert.equal(scores.undo(node, taken), true)
  assert.equal(scores.item(node).score, 82)
  assert.equal(scores.item(node).ratings, 1)
  assert.equal(JSON.parse(env.storage.get('mv-queue:root1')).length, 1)

  await scores.flush()
  assert.equal(scores.undo(node, [kept]), false)
  assert.equal(scores.item(node).score, 82)
  scores.activate(null)
})

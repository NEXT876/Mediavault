import test from 'node:test'
import assert from 'node:assert/strict'
import {
  errorText, plural, mediaKind, showsAsImage, fingerprint, fingerprintTime, videoKey, contentKey, parseRange, knownContent, mimeType, collectMedia, listFolders, sortEntries, uniqueName, isNetworkError,
  DATA_DIR, relPath, applyEvents, scoreTier, smartWeight, pickRandom, targetAngle, randomPool, parseEntries, contrastColor, labelFlipped, liveBatches, reloadOnReturn, RELOAD_AFTER, isBlankFrame,
  createViewerGestures, PINCH_COOLDOWN_MS, retryPause,
} from './logic.js'

test('mediaKind', () => {
  assert.equal(mediaKind('A.JPG'), 'image')
  assert.equal(mediaKind('clip.mov'), 'video')
  assert.equal(mediaKind('foto.heic'), null)
  assert.equal(mediaKind('ohne_endung'), null)
})
test('GIFs sit with the videos but show as images', () => {
  assert.equal(mediaKind('Anim.GIF'), 'video')
  assert.equal(mimeType('anim.gif'), 'image/gif')
  assert.equal(showsAsImage('anim.gif'), true)
  assert.equal(showsAsImage('a.png'), true)
  assert.equal(showsAsImage('clip.mp4'), false)
})
test('collectMedia walks subfolders and skips other files', () => {
  const tree = { children: [
    { name: 'a.png', directory: false },
    { name: 'notes.txt', directory: false },
    { name: 'Vom Handy', directory: true, children: [{ name: 'b.mp4', directory: false }] },
  ] }
  assert.deepEqual(collectMedia(tree).map(n => n.name), ['a.png', 'b.mp4'])
})
test('listFolders lists nested folders with path and media count, sorted', () => {
  const root = { children: [
    { name: 'b2', directory: true, children: [{ name: 'x.jpg', directory: false }] },
    { name: 'b10', directory: true, children: [
      { name: 'Vom Handy', directory: true, children: [{ name: 'v.mov', directory: false }, { name: 'n.txt', directory: false }] },
    ] },
    { name: null, directory: true, children: [] },
    { name: 'a.jpg', directory: false },
  ] }
  assert.deepEqual(listFolders(root).map(f => [f.path, f.count]),
    [['?', 0], ['b2', 1], ['b10', 1], ['b10 / Vom Handy', 1]])
})
test('sortEntries by date (newest first) and by name (numeric)', () => {
  const n = [{ name: 'b10.jpg', timestamp: 1 }, { name: 'b2.jpg', timestamp: 3 }, { name: 'a.jpg', timestamp: 2 }]
  assert.deepEqual(sortEntries(n, 'date').map(x => x.name), ['b2.jpg', 'a.jpg', 'b10.jpg'])
  assert.deepEqual(sortEntries(n, 'name').map(x => x.name), ['a.jpg', 'b2.jpg', 'b10.jpg'])
})
test('uniqueName counts up like the PC and remembers its picks', () => {
  const taken = new Set(['image.jpg'])
  assert.equal(uniqueName('IMAGE.jpg', taken), 'IMAGE-2.jpg')
  assert.equal(uniqueName('image.jpg', taken), 'image-3.jpg')
  assert.equal(uniqueName('neu.mov', taken), 'neu.mov')
})
test('mimeType', () => {
  assert.equal(mimeType('a.jpg'), 'image/jpeg')
  assert.equal(mimeType('b.MOV'), 'video/quicktime')
  assert.equal(mimeType('c.xyz'), 'application/octet-stream')
  assert.equal(mimeType('x.constructor'), 'application/octet-stream')
})
test('isNetworkError only matches fetch failures', () => {
  assert.equal(isNetworkError(new TypeError('Load failed')), true)
  assert.equal(isNetworkError(new TypeError('Failed to fetch')), true)
  assert.equal(isNetworkError(new TypeError("undefined is not an object (evaluating 'r.ok.reduce')")), false)
  assert.equal(isNetworkError(new Error('Load failed')), false)
})

test('collectMedia and listFolders hide the data folder', () => {
  const root = { children: [
    { name: DATA_DIR, directory: true, children: [{ name: 'x.jpg', directory: false }] },
    { name: 'a', directory: true, children: [{ name: 'b.jpg', directory: false }] },
  ] }
  assert.deepEqual(collectMedia(root).map(n => n.name), ['b.jpg'])
  assert.deepEqual(listFolders(root).map(f => f.path), ['a'])
})
test('relPath joins names below the root or returns null', () => {
  const root = { name: 'Bib' }
  const sub = { name: 'Vom Handy', parent: root }
  const file = { name: 'a.jpg', parent: sub }
  assert.equal(relPath(file, root), 'Vom Handy/a.jpg')
  assert.equal(relPath({ name: 'x', parent: { name: 'other', parent: {} } }, root), null)
  assert.equal(relPath({ name: 'x' }, root), null)
})
const item = (score, watched = 0, last_watched = 0, ratings = 0) => ({ title: 't', type: 'image', score, group: '', watched, last_watched, ratings })
test('applyEvents rate/set/view like the PC, input untouched', () => {
  const items = { 'A/x.jpg': item(50, 2, 100, 1) }
  const out = applyEvents(items, [
    { path: 'a/X.JPG', kind: 'rate', value: 5, at: 200 },
    { path: 'A/x.jpg', kind: 'view', at: 150 },
    { path: 'nope.jpg', kind: 'view', at: 1 },
  ])
  assert.deepEqual(Object.keys(out), ['A/x.jpg'])
  assert.deepEqual(out['A/x.jpg'], item(60, 4, 200, 2))
  assert.deepEqual(items['A/x.jpg'], item(50, 2, 100, 1))
})
test('applyEvents clamps, orders by at (stable) and keeps last_watched maximal', () => {
  const run = (score, events) => applyEvents({ p: item(score) }, events.map(e => ({ path: 'p', ...e }))).p
  assert.equal(run(95, [{ kind: 'rate', value: 5, at: 1 }]).score, 100)
  assert.equal(run(5, [{ kind: 'rate', value: 1, at: 1 }]).score, 1)
  assert.equal(run(50, [{ kind: 'rate', value: 3, at: 1 }]).score, 50)
  assert.equal(run(50, [{ kind: 'set', value: 100, at: 2 }, { kind: 'rate', value: 1, at: 1 }]).score, 100)
  assert.equal(run(50, [{ kind: 'set', value: 7, at: 1 }, { kind: 'rate', value: 4, at: 1 }]).score, 12)
  assert.equal(run(50, [{ kind: 'view', at: 9 }, { kind: 'view', at: 5 }]).last_watched, 9)
  assert.equal(run(50, [{ kind: 'set', value: 80, at: 1 }]).watched, 0)
})
test('scoreTier boundaries', () => {
  assert.deepEqual([100, 75, 74, 50, 49, 25, 24, 1].map(scoreTier),
    ['high', 'high', 'mid', 'mid', 'low', 'low', 'bad', 'bad'])
})
test('smartWeight', () => {
  const now = 1_000_000_000
  assert.equal(smartWeight(undefined, now), 70)
  assert.equal(smartWeight(item(80), now), 100)
  assert.ok(Math.abs(smartWeight(item(80, 2), now) - 100 * 0.85 ** 2) < 1e-9)
  assert.ok(Math.abs(smartWeight(item(80, 0, now - 3600), now) - 30) < 1e-9)
  assert.ok(Math.abs(smartWeight(item(80, 0, now - 3 * 86400), now) - 60) < 1e-9)
  assert.equal(smartWeight(item(80, 0, now - 8 * 86400), now), 100)
  assert.equal(smartWeight(item(1, 40, now - 100), now), 1)
})
test('pickRandom uniform, weighted, recent and empty', () => {
  const pool = ['a', 'b', 'c']
  assert.equal(pickRandom([], null, []), null)
  assert.equal(pickRandom(pool, null, [], () => 0), 'a')
  assert.equal(pickRandom(pool, null, [], () => 0.99), 'c')
  assert.equal(pickRandom(pool, null, ['a'], () => 0), 'b')
  assert.equal(pickRandom(pool, null, pool, () => 0), 'a') // whole pool recent: ignore recent
  const w = { a: 1, b: 1, c: 8 }
  assert.equal(pickRandom(pool, x => w[x], [], () => 0.05), 'a')
  assert.equal(pickRandom(pool, x => w[x], [], () => 0.15), 'b')
  assert.equal(pickRandom(pool, x => w[x], [], () => 0.5), 'c')
  assert.equal(pickRandom(pool, x => w[x], ['c'], () => 0.99), 'b')
})
test('targetAngle matches the PC wheel', () => {
  // expected values from mediavault.extras.wheel.page.target_angle
  assert.equal(targetAngle(10, 2, 8, 4), 1687.5)
  assert.equal(targetAngle(0, 0, 5, 4), 1764)
  assert.equal(targetAngle(123.5, 7, 8, 6), 2542.5)
  assert.equal(targetAngle(700, 3, 3, 1), 1740) // too few turns: pushed past 3.2
  assert.equal(targetAngle(50, 1, 2, 3.3), 1530)
})

test('randomPool filters by kind and group', () => {
  const nodes = ['a.png', 'b.jpg', 'v.mp4', 'x.txt'].map(name => ({ name }))
  const groups = { 'a.png': 'Natur', 'v.mp4': 'Reise' }
  const itemOf = n => (groups[n.name] ? { group: groups[n.name] } : null)
  const names = (spec) => randomPool(nodes, spec, itemOf).map(n => n.name)
  assert.deepEqual(names({ kinds: ['image'], groups: null }), ['a.png', 'b.jpg'])
  assert.deepEqual(names({ kinds: ['image', 'video'], groups: null }), ['a.png', 'b.jpg', 'v.mp4'])
  assert.deepEqual(names({ kinds: ['image', 'video'], groups: ['Natur', 'Reise'] }), ['a.png', 'v.mp4'])
  assert.deepEqual(names({ kinds: ['video'], groups: ['Natur'] }), [])
  assert.deepEqual(names({ kinds: [], groups: null }), [])
})

test('parseEntries keeps trimmed non-empty lines', () => {
  assert.deepEqual(parseEntries(' Pizza \n\n  \r\nSushi\r\n\tDöner'), ['Pizza', 'Sushi', 'Döner'])
  assert.deepEqual(parseEntries(''), [])
  assert.deepEqual(parseEntries(' \n \n'), [])
})

test('contrastColor matches the PC wheel labels', () => {
  // from mediavault.extras.wheel.page.WHEEL_SLICE_COLORS: blue, coral, yellow, green, lavender, turquoise
  const dark = '#11141c', white = '#ffffff'
  assert.deepEqual(['#4f8cff', '#ff6b6b', '#ffd93d', '#2f9e6f', '#b983ff', '#25c4a8'].map(contrastColor), [dark, dark, dark, white, dark, dark])
  assert.equal(contrastColor('#000000'), white)
  assert.equal(contrastColor('#ffffff'), dark)
  assert.equal(contrastColor('#7c6cf6'), white)
})

test('labelFlipped: no wheel label is upside down', () => {
  // text direction on screen: outward (sin mid, -cos mid) when not flipped, inward when flipped; readable = pointing right (or down)
  const readable = mid => (labelFlipped(mid) ? -1 : 1) * Math.sin(mid * Math.PI / 180) >= -1e-9
  for (const mid of [22.5, 45, 90, 135, 180, 225, 270, 315, 337.5]) assert.ok(readable(mid), `label at ${mid} degrees`)
  assert.deepEqual([45, 90, 180].map(labelFlipped), [false, false, false])
  assert.deepEqual([181, 270, 315].map(labelFlipped), [true, true, true])
})

test('liveBatches keeps pending and still-present confirmed batches, drops applied and rejected ones', () => {
  const sent = [{ name: 'applied.json' }, { name: 'pending.json', pending: true }, { name: 'present.json' }, { name: 'missing.json' }]
  const kept = liveBatches(sent, new Set(['applied.json']), new Set(['present.json', 'applied.json']))
  assert.deepEqual(kept.map(b => b.name), ['pending.json', 'present.json'])
})

test('fingerprint matches the MEGA SDK', () => {
  const b64 = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0))
  // MEGA's default .megaignore; checksum and time from the MEGA desktop app's log
  const ignore = new TextEncoder().encode('﻿' + ['-:Thumbs.db', '-:desktop.ini', '-:~*', '-:.*', '-:*~.*',
    '-:*.crdownload', '-:*.sb-????????-??????', '-:*.tmp', ''].join('\r\n'))
  assert.equal(ignore.length, 100)
  const fp = b64(fingerprint(ignore, 1795819792))
  assert.deepEqual([...fp.subarray(0, 16)], [...b64('zcVHvjqe_b3S2jNSTelWDw')])
  assert.deepEqual([...fp.subarray(16)], [4, 0x10, 0x09, 0x0a, 0x6b]) // byte count, then the time little-endian
  assert.equal(fingerprint(new Uint8Array([1, 2, 3]), 0), 'AQIDAAAAAAAAAAAAAAAAAAA') // tiny files are their own checksum
})

test('contentKey matches the same content regardless of its time', () => {
  const photo = new Uint8Array(50000).map((_, i) => (i * 7) % 256)
  const other = photo.slice(); other[0] ^= 1 // first sample block differs
  const key = (bytes, t) => contentKey(fingerprint(bytes, t), bytes.length)
  assert.equal(key(photo, 1700000000), key(photo, 1800000000))
  assert.notEqual(key(photo, 1700000000), key(other, 1700000000))
  assert.notEqual(key(photo, 0), key(photo.subarray(0, 49999), 0)) // size counts
  assert.equal(contentKey(undefined, 5), '')
})
test('knownContent collects the fingerprinted files only', () => {
  const fp = fingerprint(new Uint8Array([9, 9, 9]), 1)
  const nodes = [{ size: 3, attributes: { c: fp } }, { size: 4, attributes: { n: 'old.jpg' } }, { size: 5 }]
  assert.deepEqual([...knownContent(nodes)], [contentKey(fp, 3)])
})

test('parseRange cuts ranges to the file and the chunk size', () => {
  assert.deepEqual(parseRange('bytes=0-1', 100, 10), { start: 0, end: 1 })
  assert.deepEqual(parseRange('bytes=0-', 100, 10), { start: 0, end: 9 })
  assert.deepEqual(parseRange('bytes=95-200', 100, 10), { start: 95, end: 99 })
  assert.deepEqual(parseRange('bytes=-5', 100, 10), { start: 95, end: 99 })
  assert.equal(parseRange('bytes=100-', 100, 10), null)
  assert.equal(parseRange('bytes=5-2', 100, 10), null)
  assert.equal(parseRange('items=0-1', 100, 10), null)
})

test('a video picked again in another encoding is known by name and recording time', () => {
  const t = 1756134561 // 2025-08-25 17:09:21
  const original = { name: 'ScreenRecording_1.mov', size: 130523441, attributes: { c: fingerprint(new Uint8Array([1, 2, 3]), t) } }
  assert.equal(fingerprintTime(original.attributes.c), t)
  const known = knownContent([original])
  assert.ok(known.has(videoKey('ScreenRecording_1.mov', t + 0.4))) // the HEVC copy iOS hands out next time
  const renamed = knownContent([{ ...original, name: 'ScreenRecording_1-2.mov' }]) // the name was taken
  assert.ok(renamed.has(videoKey('ScreenRecording_1.MOV', t)))
  const trip = knownContent([{ ...original, name: 'trip-1.mp4' }])
  assert.ok(!trip.has(videoKey('trip-2.mp4', t))) // another clip saved in the same second
  assert.ok(!known.has(videoKey('ScreenRecording_1.mov', t + 3600))) // another recording with the same name
  assert.equal(videoKey('IMG_1.jpeg', t), '') // pictures keep the exact content check
  assert.equal(videoKey('a.mov', 0), '')
})

test('reloadOnReturn starts over after a longer break unless busy', () => {
  assert.equal(reloadOnReturn(RELOAD_AFTER - 1, false), false) // a quick app switch keeps the page
  assert.equal(reloadOnReturn(RELOAD_AFTER, false), true)
  assert.equal(reloadOnReturn(10 * RELOAD_AFTER, true), false) // an upload or an open video is not cut off
})

test('isBlankFrame detects transparent, black, and near-black frames while keeping dark content', () => {
  const frame = (n, fn) => {
    const buf = new Uint8ClampedArray(n * 4)
    for (let i = 0; i < n; i++) {
      const [r, g, b, a] = fn(i)
      buf[i * 4] = r; buf[i * 4 + 1] = g; buf[i * 4 + 2] = b; buf[i * 4 + 3] = a
    }
    return buf
  }
  assert.equal(isBlankFrame(new Uint8ClampedArray(0)), true)
  assert.equal(isBlankFrame(frame(100, () => [255, 255, 255, 0])), true) // fully transparent
  assert.equal(isBlankFrame(frame(100, () => [0, 0, 0, 255])), true) // pure black
  assert.equal(isBlankFrame(frame(100, () => [16, 16, 16, 255])), true) // limited-range video black
  assert.equal(isBlankFrame(frame(100, i => (i === 0 ? [255, 255, 255, 255] : [0, 0, 0, 255]))), true) // < 2% lit
  assert.equal(isBlankFrame(frame(100, i => (i < 3 ? [40, 40, 40, 255] : [0, 0, 0, 255]))), false) // >= 2% lit
  assert.equal(isBlankFrame(frame(100, () => [120, 80, 40, 255])), false) // normal frame
})

test('fingerprintTime returns 0 for malformed or truncated strings and knownContent survives them', () => {
  assert.equal(fingerprintTime('!!!not-base64-at-all!!!'), 0)
  assert.equal(fingerprintTime('short'), 0)
  const nodes = [
    { name: 'clip.mp4', size: 100, attributes: { c: '!!!not-base64-at-all!!!' } },
    { name: 'ok.jpg', size: 3, attributes: { c: fingerprint(new Uint8Array([1, 2, 3]), 10) } },
  ]
  const known = knownContent(nodes)
  assert.equal(known.has(contentKey(nodes[1].attributes.c, 3)), true)
})

const pt = (id, x, y) => ({ identifier: id, clientX: x, clientY: y })
const touchEv = (touches, changed = touches, extra = {}) => ({ touches, changedTouches: changed, ...extra })

test('createViewerGestures: single-finger swipes, taps, vertical drag, and rapid consecutive swipes', () => {
  const g = createViewerGestures()
  // Swipe left -> next (dir: 1)
  g.onTouchStart(touchEv([pt(1, 300, 200)]), { now: 100 })
  g.onTouchMove(touchEv([pt(1, 200, 205)]), { now: 120 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(1, 220, 205)]), { now: 140 }), { type: 'swipe', dir: 1 })
  // Immediately swipe right (no cooldown after single-finger swipe) -> previous (dir: -1)
  g.onTouchStart(touchEv([pt(2, 100, 200)]), { now: 150 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(2, 180, 210)]), { now: 170 }), { type: 'swipe', dir: -1 })
  // Vertical drag -> ignored
  g.onTouchStart(touchEv([pt(3, 200, 200)]), { now: 200 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(3, 260, 300)]), { now: 230 }), null)
  // Short drag (> 10px, < 50px) -> neither tap nor swipe
  g.onTouchStart(touchEv([pt(4, 200, 200)]), { now: 300 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(4, 230, 200)]), { now: 320 }), null)
  // Tap (<= 10px) -> toggle-chrome
  g.onTouchStart(touchEv([pt(5, 200, 200)]), { now: 400 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(5, 205, 204)]), { now: 420 }), { type: 'toggle-chrome' })
})

test('createViewerGestures: staggered 2-finger pinch-out and pinch-in never trigger swipe or tap', () => {
  const g = createViewerGestures()
  // Pinch-out: finger 1 lands, finger 2 lands, both move >50px apart, finger 2 lifts, finger 1 drifts and lifts
  g.onTouchStart(touchEv([pt(1, 200, 200)], [pt(1, 200, 200)]), { now: 1000 })
  g.onTouchStart(touchEv([pt(1, 210, 200), pt(2, 230, 200)], [pt(2, 230, 200)]), { now: 1020 })
  g.onTouchMove(touchEv([pt(1, 120, 200), pt(2, 320, 200)]), { now: 1050 })
  assert.equal(g.onTouchEnd(touchEv([pt(1, 120, 200)], [pt(2, 320, 200)]), { now: 1070 }), null)
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 100, 200)]), { now: 1090 }), null)

  // Pinch-in: finger 1 at 100, finger 2 at 350, move together, finger 1 lifts first, finger 2 drifts >50px before lifting
  g.onTouchStart(touchEv([pt(1, 100, 200)], [pt(1, 100, 200)]), { now: 2000 })
  g.onTouchStart(touchEv([pt(1, 100, 200), pt(2, 350, 200)], [pt(2, 350, 200)]), { now: 2020 })
  g.onTouchMove(touchEv([pt(1, 200, 200), pt(2, 240, 200)]), { now: 2050 })
  assert.equal(g.onTouchEnd(touchEv([pt(2, 240, 200)], [pt(1, 200, 200)]), { now: 2070 }), null)
  assert.equal(g.onTouchEnd(touchEv([], [pt(2, 230, 200)]), { now: 2090 }), null)
})

test('createViewerGestures: simultaneous multi-touch start/end and 3-finger touch are ignored', () => {
  const g = createViewerGestures()
  g.onTouchStart(touchEv([pt(1, 100, 100), pt(2, 200, 100)], [pt(1, 100, 100), pt(2, 200, 100)]), { now: 1000 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 10, 100), pt(2, 290, 100)]), { now: 1050 }), null)

  // 3-finger touch
  g.onTouchStart(touchEv([pt(1, 100, 100)]), { now: 2000 })
  g.onTouchStart(touchEv([pt(1, 100, 100), pt(2, 150, 100), pt(3, 200, 100)], [pt(2, 150, 100), pt(3, 200, 100)]), { now: 2020 })
  assert.equal(g.onTouchEnd(touchEv([pt(3, 200, 100)], [pt(1, 100, 100), pt(2, 150, 100)]), { now: 2040 }), null)
  assert.equal(g.onTouchEnd(touchEv([], [pt(3, 300, 100)]), { now: 2060 }), null)
})

test('createViewerGestures: zoomed viewport blocks horizontal pan swipes while still allowing chrome taps', () => {
  const g = createViewerGestures()
  // 1-finger pan while zoomed in (scale 2.0) -> null
  g.onTouchStart(touchEv([pt(1, 300, 200)]), { scale: 2.0, now: 1000 })
  g.onTouchMove(touchEv([pt(1, 180, 200)]), { scale: 2.0, now: 1030 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 150, 200)]), { scale: 2.0, now: 1060 }), null)

  // 1-finger tap while zoomed in -> toggle-chrome
  g.onTouchStart(touchEv([pt(2, 200, 200)]), { scale: 2.0, now: 1500 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(2, 202, 201)]), { scale: 2.0, now: 1520 }), { type: 'toggle-chrome' })
})

test('createViewerGestures: zoom-out to scale 1.0 and rubber-band <1.0 pinch-in are suppressed', () => {
  const g = createViewerGestures()
  // Zoom out from 2.0 to 1.0
  g.onTouchStart(touchEv([pt(1, 200, 200)]), { scale: 2.0, now: 1000 })
  g.onTouchMove(touchEv([pt(1, 130, 200)]), { scale: 1.5, now: 1030 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 100, 200)]), { scale: 1.0, now: 1060 }), null)

  // Safari pinch-in rubber-band below 1.0 (0.9 on move, snaps back to 1.0 on end)
  g.onTouchStart(touchEv([pt(2, 300, 200)]), { scale: 1.0, now: 2000 })
  g.onTouchMove(touchEv([pt(2, 240, 200)]), { scale: 0.9, now: 2030 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(2, 200, 200)]), { scale: 1.0, now: 2060 }), null)
})

test('createViewerGestures: Safari gesture* events block touches and enforce PINCH_COOLDOWN_MS', () => {
  const g = createViewerGestures()
  // Alongside touches
  g.onTouchStart(touchEv([pt(1, 300, 200)]), { now: 1000 })
  g.onGestureStart({ now: 1010 })
  g.onGestureChange({ now: 1030 })
  g.onGestureEnd({ now: 1050 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 180, 200)]), { now: 1070 }), null)

  // Trackpad-only gesture followed by touch swipe within cooldown -> blocked
  g.onGestureStart({ now: 2000 })
  g.onGestureEnd({ now: 2100 })
  g.onTouchStart(touchEv([pt(2, 300, 200)]), { now: 2150 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(2, 180, 200)]), { now: 2100 + PINCH_COOLDOWN_MS - 1 }), null)

  // Single-finger swipe after cooldown -> allowed
  g.onTouchStart(touchEv([pt(3, 300, 200)]), { now: 2100 + PINCH_COOLDOWN_MS })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(3, 180, 200)]), { now: 2100 + PINCH_COOLDOWN_MS + 20 }), { type: 'swipe', dir: 1 })
})

test('createViewerGestures: TouchEvent.scale, touchcancel, and visualViewport resize scale changes', () => {
  const g = createViewerGestures()
  // TouchEvent.scale !== 1 suppresses swipe
  g.onTouchStart(touchEv([pt(1, 300, 200)]), { now: 1000 })
  g.onTouchMove(touchEv([pt(1, 200, 200)], [pt(1, 200, 200)], { scale: 1.25 }), { now: 1020 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(1, 150, 200)]), { now: 1050 }), null)

  // touchcancel cancels gesture
  g.onTouchStart(touchEv([pt(2, 300, 200)]), { now: 2000 })
  g.onTouchCancel(touchEv([]), { now: 2020 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(2, 150, 200)]), { now: 2040 }), null)

  // Unchanged visualViewport scale (1.0) does not suppress swipe
  g.onTouchStart(touchEv([pt(3, 300, 200)]), { scale: 1.0, now: 3000 })
  g.onViewportScale(1.0, 3010)
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(3, 180, 200)]), { scale: 1.0, now: 3030 }), { type: 'swipe', dir: 1 })

  // Changed visualViewport scale suppresses swipe
  g.onTouchStart(touchEv([pt(4, 300, 200)]), { scale: 1.0, now: 4000 })
  g.onViewportScale(1.4, 4010)
  assert.equal(g.onTouchEnd(touchEv([], [pt(4, 180, 200)]), { scale: 1.0, now: 4030 }), null)
})

test('createViewerGestures: #vfoot, buttons, identifier mismatch, and reset()', () => {
  const g = createViewerGestures()
  // #vfoot drag or tap -> keep-chrome (never swipe)
  g.onTouchStart(touchEv([pt(1, 300, 500)]), { onFoot: true, now: 100 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(1, 100, 500)]), { onFoot: true, now: 120 }), { type: 'keep-chrome' })

  // Button tap or drag -> ignored
  g.onTouchStart(touchEv([pt(2, 50, 50)]), { onButton: true, now: 200 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(2, 50, 50)]), { onButton: true, now: 220 }), null)
  g.onTouchStart(touchEv([pt(3, 50, 50)]), { onButton: true, now: 300 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(3, 200, 50)]), { onButton: false, now: 320 }), null)

  // Mismatched touch identifier on touchend -> null
  g.onTouchStart(touchEv([pt(4, 300, 200)]), { now: 400 })
  assert.equal(g.onTouchEnd(touchEv([], [pt(99, 100, 200)]), { now: 420 }), null)

  // reset() clears in-flight gesture and cooldown
  g.onGestureStart({ now: 500 })
  g.reset(1.0)
  g.onTouchStart(touchEv([pt(5, 300, 200)]), { scale: 1.0, now: 510 })
  assert.deepEqual(g.onTouchEnd(touchEv([], [pt(5, 180, 200)]), { scale: 1.0, now: 530 }), { type: 'swipe', dir: 1 })
})


test('sortEntries by name follows the shown title', () => {
  const nodes = [{ name: 'a.png' }, { name: 'b.png' }, { name: 'c.png' }]
  const titles = { 'a.png': 'Zebra', 'b.png': 'Apfel', 'c.png': 'Mitte' }
  assert.deepEqual(sortEntries(nodes, 'name', n => titles[n.name]).map(n => n.name), ['b.png', 'c.png', 'a.png'])
})

test('retryPause waits out the delay and an offline phase, and ends when cancelled', async () => {
  let checks = 0
  const start = Date.now()
  await retryPause(20, { online: () => ++checks > 3, cancelled: () => false, step: 5 })
  assert.ok(Date.now() - start >= 19 && checks > 3)
  let stop = false
  setTimeout(() => { stop = true }, 15)
  await retryPause(0, { online: () => false, cancelled: () => stop, step: 5 }) // would never end otherwise
  assert.ok(stop)
})

test('sorted-out items never enter the random pool, unknown files do', () => {
  const nodes = [{ name: 'low.jpg' }, { name: 'ok.jpg' }, { name: 'new.jpg' }]
  const items = { 'low.jpg': { score: 20, group: 'G' }, 'ok.jpg': { score: 21, group: 'G' } }
  const pool = groups => randomPool(nodes, { kinds: ['image'], groups }, n => items[n.name]).map(n => n.name)
  assert.deepEqual(pool(null), ['ok.jpg', 'new.jpg'])
  assert.deepEqual(pool(['G']), ['ok.jpg'])
})

test('plural', () => {
  assert.equal(plural(1, 'Datei', 'Dateien'), '1 Datei')
  assert.equal(plural(0, 'Datei', 'Dateien'), '0 Dateien')
})

test('sortEntries by score and by last viewing, files without an item last', () => {
  const nodes = [{ name: 'a' }, { name: 'b' }, { name: 'c' }]
  const items = { a: { score: 30, last_watched: 9 }, c: { score: 80, last_watched: 2 } }
  const sorted = mode => sortEntries(nodes, mode, n => n.name, n => items[n.name]).map(n => n.name)
  assert.deepEqual(sorted('score'), ['c', 'a', 'b'])
  assert.deepEqual(sorted('watched'), ['a', 'c', 'b'])
})

test('errorText names the cause and never shows a raw message', () => {
  assert.equal(errorText(new TypeError('Failed to fetch')), 'Keine Verbindung')
  assert.equal(errorText(new Error('x'), false), 'Keine Verbindung')
  assert.equal(errorText(new Error('EOVERQUOTA (-17): Request over quota')), 'Der MEGA-Speicher ist voll')
  assert.equal(errorText(new Error('secret internals')), 'MEGA hat einen Fehler gemeldet')
})

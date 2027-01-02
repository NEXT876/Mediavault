// Random picks like the desktop app (MediaDatabase.get_random): pool, smart weights, last picks excluded.
import { collectMedia, randomPool, pickRandom, smartWeight, sortedOut } from './logic.js'
import * as scores from './scores.js'

const RECENT_PICKS = 2
let recent = [] // last picks of this folder, kept across random sessions
let sess = null // { pool, weightOf, history: [node], pos } while the viewer was opened by Zufall

export const active = () => !!sess
export const end = () => { sess = null }
export const reset = () => { recent = []; sess = null } // folder changed

function draw() {
  // a rating during the session may have sorted items out; when none is left, stay on the current one
  const pool = sess.pool.filter(n => !sortedOut(scores.item(n)))
  const node = pickRandom(pool, sess.weightOf, recent) ?? sess.history[sess.pos]
  if (!node) return null
  recent = [...recent.filter(n => n !== node), node].slice(-RECENT_PICKS)
  sess.history.length = sess.pos + 1 // a new pick after going back drops the forward history
  sess.history.push(node)
  sess.pos = sess.history.length - 1
  return node
}

// spec: { nodes?: draw from these instead of the whole folder, kinds: ['image'|'video'], groups?: [names], smart }. Returns the first pick, or null (pool empty, no session).
export function begin(folder, { nodes, kinds, groups = null, smart }) {
  const pool = randomPool(nodes ?? collectMedia(folder), { kinds, groups }, scores.item)
  if (!pool.length) {
    sess = null
    return null
  }
  // without MediaVault data scores.item is null and every weight is equal, so smart behaves like normal
  sess = { pool, weightOf: smart ? n => smartWeight(scores.item(n), Date.now() / 1000) : null, history: [], pos: -1 }
  return draw()
}

export const again = draw
export const hasPrev = () => sess?.pos > 0
// A deleted item leaves the pool and the history.
export function drop(node) {
  recent = recent.filter(n => n !== node)
  if (!sess) return
  sess.pool = sess.pool.filter(n => n !== node)
  sess.pos -= sess.history.slice(0, sess.pos + 1).filter(n => n === node).length
  sess.history = sess.history.filter(n => n !== node)
}
export const prev = () => sess.pos > 0 ? sess.history[--sess.pos] : null
export const next = () => sess.pos < sess.history.length - 1 ? sess.history[++sess.pos] : draw()

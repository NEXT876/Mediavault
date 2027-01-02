// Rating panel of the viewer: title, stats line, buttons 1-5 and "Score setzen". Data and queue live in scores.js.
import * as scores from './scores.js'
import { plural } from './logic.js'

const $ = id => document.getElementById(id)
const DELTA = { 1: '−10', 2: '−5', 3: '±0', 4: '+5', 5: '+10' } // same as the tooltips of the desktop app
const UNDO_TIME = 6000
let node = null, hint = ''
let change = null // { from, events, timer }: the ratings "Rückgängig" takes back

const make = (tag, props = {}) => Object.assign(document.createElement(tag), props)

$('rbtns').replaceChildren(...Object.entries(DELTA).map(([r, d]) => {
  const b = make('button')
  b.append(make('b', { textContent: r }), make('small', { textContent: d }))
  b.dataset.r = r
  b.setAttribute('aria-label', `Bewertung ${r}: Score ${d}`)
  return b
}))

function closeForm() {
  const inForm = $('rform').contains(document.activeElement)
  $('rform').hidden = true
  $('rrow').hidden = !node || !scores.item(node)
  if (inForm && !$('rrow').hidden) $('rset').focus()
}

export function render() {
  const it = node && scores.item(node)
  $('vttl').textContent = node ? [scores.title(node), it?.group].filter(Boolean).join(' · ') : ''
  $('rundo').hidden = !it || !change
  if (!it) $('rstats').textContent = hint
  else if (change) $('rstats').replaceChildren(make('b', { textContent: `Score ${change.from} → ${it.score}` }))
  else {
    $('rstats').replaceChildren(make('b', { textContent: `Score ${it.score}/100` }),
      make('span', { className: 'more', textContent: ` · ${it.watched}× angesehen · ${plural(it.ratings, 'Bewertung', 'Bewertungen')}` }))
  }
  $('rstats').hidden = !$('rstats').textContent
}

function endChange() {
  clearTimeout(change?.timer)
  change = null
}

// null empties the panel (viewer closed); why: shown instead of the buttons for a file without a score
export function showRating(n, why = '') {
  if (n !== node) endChange()
  node = n
  hint = why
  closeForm()
  render()
}

function rate(kind, value) {
  const from = change?.from ?? scores.item(node).score
  const event = scores.record(node, kind, value)
  if (!event) return
  const events = [...(change?.events ?? []), event]
  endChange()
  change = { from, events, timer: setTimeout(() => { endChange(); render() }, UNDO_TIME) }
  render()
}

$('rbtns').onclick = e => {
  const btn = e.target.closest('button')
  if (!btn || !node) return
  rate('rate', +btn.dataset.r)
  btn.classList.add('ok') // brief confirmation
  setTimeout(() => btn.classList.remove('ok'), 500)
}
$('rundo').onclick = () => {
  const { events } = change
  endChange()
  const done = scores.undo(node, events)
  render()
  if (!done) $('rstats').textContent = 'Schon übertragen. Score mit ✎\uFE0E ändern.'
  $('rbtns').querySelector('button').focus({ preventScroll: true })
}
$('rset').onclick = () => {
  $('rrow').hidden = true
  $('rform').hidden = false
  $('rval').value = scores.item(node).score
  $('rval').focus()
  $('rval').select()
}
$('rcancel').onclick = closeForm
$('rval').onkeydown = e => { if (e.key === 'Escape') { e.stopPropagation(); closeForm() } }
$('rform').onsubmit = e => {
  e.preventDefault() // the browser has already checked 1-100
  rate('set', +$('rval').value)
  closeForm()
}

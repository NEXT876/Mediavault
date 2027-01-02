import { login, restoreSession, logout, getFile, streamUrl, stopStream, answerRange, STREAM_MIN, streamFailed, cachedThumb, makeThumb, exportThumb, trash, upload, epoch, findLibrary, loadExport, cachedExport, saveCachedExport } from './mega.js'
import { DATA_DIR, mediaKind, showsAsImage, knownContent, collectMedia, listFolders, sortEntries, isNetworkError, errorText, plural, scoreTier, sortedOut, relPath, retryPause, reloadOnReturn, createViewerGestures } from './logic.js'
import * as scores from './scores.js'
import { showRating, render as renderRating } from './rating.js'
import * as random from './random.js'
import { chooseGroups } from './sheet.js'
import { initWheel } from './wheel.js'

const $ = id => document.getElementById(id)
const store = {
  get: k => { try { return localStorage.getItem(k) } catch { return null } },
  set: (k, v) => { try { localStorage.setItem(k, v) } catch {} },
}
// state.lib: undefined while loading, null without MediaVault data, else { root, dataDir, export }
const state = { storage: null, folder: null, lib: null, page: 'image', order: [], entries: [], tiles: new Map() }
let thumbUrls = []

// ---- theme (palettes live in index.html) ----
const THEMES = { dark: 'Dunkel', light: 'Hell', neon: 'Neon' }
function applyTheme(name) {
  const theme = Object.hasOwn(THEMES, name) ? name : 'dark'
  document.documentElement.dataset.theme = theme
  store.set('mv-theme', theme) // the next start shows it before the export is loaded
  const bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim()
  document.querySelector('meta[name="theme-color"]').content = bg
}
applyTheme(store.get('mv-theme'))

function show(id) {
  for (const s of ['s-start', 's-offline', 's-login', 's-folder', 's-lib']) $(s).hidden = s !== id
}

navigator.serviceWorker?.register('./sw.js').catch(e => console.warn('no service worker', e))
navigator.serviceWorker?.addEventListener('message', e => { if (e.data?.kind === 'range') answerRange(e.data, e.ports[0]) })

// Where the app was before reloadOnReturn() started it over; sessionStorage, so a fresh start begins at the top
function takePlace() {
  try {
    const place = JSON.parse(sessionStorage.getItem('mv-place'))
    sessionStorage.removeItem('mv-place')
    return place
  } catch { return null }
}
function keepPlace() {
  const f = $('filter').selectedOptions[0]
  try { sessionStorage.setItem('mv-place', JSON.stringify({ page: state.page, y: scrollY, search: $('search').value, filter: [f.text, f.value] })) } catch {}
}

async function start() {
  show('s-start')
  $('slow').hidden = true
  const slow = setTimeout(() => { $('slow').hidden = false }, 8000)
  try {
    state.storage = await restoreSession()
  } catch (err) {
    console.error('start failed', err)
    $('offline-msg').textContent = `${errorText(err, navigator.onLine)}.`
    show('s-offline')
    return
  } finally {
    clearTimeout(slow)
  }
  state.storage ? afterLogin() : show('s-login')
}

function afterLogin() {
  const saved = state.storage.files[store.get('mv-folder')]
  // a folder deleted elsewhere is still found by its id: uploads would land in the rubbish bin
  saved?.directory && relPath(saved, state.storage.trash) === null ? openFolder(saved, takePlace()) : showFolders()
}

// Any MEGA folder can be opened, with or without a MediaVault config behind it.
function showFolders() {
  const root = state.storage.root
  const items = [{ node: root, path: 'Alles (Cloud Drive)', count: collectMedia(root).length }, ...listFolders(root)]
  $('folder-list').replaceChildren(...items.map(({ node, path, count }) => {
    const b = document.createElement('button')
    b.className = 'btn folder'
    b.append(path, Object.assign(document.createElement('span'), { textContent: (node === state.folder ? 'geöffnet · ' : '') + plural(count, 'Datei', 'Dateien') }))
    if (node === state.folder) b.setAttribute('aria-current', 'true')
    b.onclick = () => openFolder(node)
    return b
  }))
  $('folder-cancel').hidden = !state.folder
  show('s-folder')
  scrollTo(0, 0)
}

function openFolder(folder, place = null) {
  libToken++
  clearLibRetry()
  store.set('mv-folder', folder.nodeId)
  state.folder = folder
  state.lib = undefined
  scores.flush() // the old library's queue (a no-op without one)
  scores.activate(null)
  random.reset()
  renderFilter()
  $('search').value = place?.search ?? ''
  $('filter').value = ''
  // the group list comes with the PC's data; until then the remembered choice stands in for it
  if (place?.filter[1]) $('filter').add(new Option(...place.filter, true, true))
  renderLibState(); wheel.refresh()
  for (const e of document.querySelectorAll('.fname')) e.textContent = folder === state.storage.root ? 'Alles (Cloud Drive)' : folder.name
  show('s-lib')
  showPage(place?.page ?? gridTab(), true)
  state.scroll = place?.y
  if (place && !place.filter[1]) restoreScroll()
  loadLibrary(folder) // after the grid: the export never blocks it
}

function restoreScroll() {
  if (state.scroll) scrollTo(0, state.scroll)
  state.scroll = 0
}

let libToken = 0
let retryLibCleanup = null

function clearLibRetry() {
  retryLibCleanup?.()
  retryLibCleanup = null
}

function syncViewerRating() {
  if (!shown) return
  showRating(shown, !state.lib ? ''
    : !state.lib.export ? 'Bewerten geht erst, wenn die Daten vom PC geladen sind.'
    : state.lib.cached ? '' : 'Noch nicht bewertbar: MediaVault am PC einmal starten.')
}

function applyLibrary(found, data, { cached = false } = {}) {
  state.lib = found && { root: found.root, dataDir: found.dataDir, export: data, cached }
  // a data folder whose export failed to load (offline) keeps the remembered theme
  if (!found || data) applyTheme(data?.theme)
  scores.activate(state.lib, { cached })
  // the data just loaded may change the "name" order and which items are sorted out
  renderFilter()
  state.stale = shown != null // the viewer keeps its order, so sort again once it closes
  const entries = gridEntries()
  if (entries.length !== state.entries.length || entries.some((n, i) => n !== state.entries[i])) renderGrid()
  restoreScroll() // a remembered group filter shows its tiles only now
  state.tiles.forEach(refreshTile)
  syncViewerRating()
  // tiles drawn before the export arrived show ▶ or the phone's own frame; retry visible ones the PC has a preview for
  if (data) state.tiles.forEach(t => { if (t.seen && !t.pcThumb && scores.item(t.node)?.thumb) enqueue(t) })
  renderLibState(); wheel.refresh()
}

async function loadLibrary(folder, retryStep = 0) {
  const me = ++libToken
  clearLibRetry()
  let found = null, data = null
  try {
    found = findLibrary(folder)
    if (found && !state.lib?.export) {
      const cached = await cachedExport(found.root.nodeId)
      if (me !== libToken || folder !== state.folder) return
      if (cached) applyLibrary(found, cached, { cached: true })
    }
    const backoff = [400, 1000, 2000]
    for (let attempt = 0; attempt < 4; attempt++) {
      found = findLibrary(folder)
      if (!found) break
      data = await loadExport(found.exportNode)
      if (me !== libToken || folder !== state.folder) return
      if (data) break
      if (attempt < backoff.length) await new Promise(r => setTimeout(r, backoff[attempt]))
      if (me !== libToken || folder !== state.folder) return
    }
  } catch (e) {
    console.warn('library data lookup failed', e)
    if (me === libToken && folder === state.folder && !state.lib?.export) applyLibrary(found, null)
    return
  }
  if (me !== libToken || folder !== state.folder) return // another folder or a logout in the meantime
  if (data) {
    saveCachedExport(found.root.nodeId, data)
    applyLibrary(found, data, { cached: false })
    return
  }
  if (!state.lib?.export) applyLibrary(found, null)
  const retry = () => {
    if (document.hidden || me !== libToken || folder !== state.folder || (state.lib?.export && !state.lib.cached)) return
    clearLibRetry()
    loadLibrary(folder, 0)
  }
  const onNode = node => {
    if (node?.name === 'phone.json' || node?.name === DATA_DIR) retry()
  }
  document.addEventListener('visibilitychange', retry)
  addEventListener('online', retry)
  const storage = state.storage
  storage?.on?.('add', onNode)
  storage?.on?.('update', onNode)
  const delays = [10000, 30000, 60000]
  const delay = found && retryStep < delays.length ? delays[retryStep] : 0
  const timer = delay ? setTimeout(() => {
    if (me !== libToken || folder !== state.folder || (state.lib?.export && !state.lib.cached)) return
    clearLibRetry()
    loadLibrary(folder, retryStep + 1)
  }, delay) : 0
  retryLibCleanup = () => {
    clearTimeout(timer)
    document.removeEventListener('visibilitychange', retry)
    removeEventListener('online', retry)
    if (storage?.off) {
      storage.off('add', onNode)
      storage.off('update', onNode)
    } else if (storage?.removeListener) {
      storage.removeListener('add', onNode)
      storage.removeListener('update', onNode)
    }
  }
}

// ---- navigation: one markup, bottom tab bar on phones, sidebar on iPad ----
const VIEWS = { image: 'library', video: 'library', random: 'random', wheel: 'wheel', more: 'more' }
function showPage(page, force) {
  if (page === state.page && !force) return
  state.page = page
  if (VIEWS[page] === 'library') store.set('mv-tab', page)
  for (const v of document.querySelectorAll('[data-view]')) v.hidden = v.dataset.view !== VIEWS[page]
  for (const b of document.querySelectorAll('#nav [data-page]')) {
    if (b.dataset.page === page) b.setAttribute('aria-current', 'page')
    else b.removeAttribute('aria-current')
  }
  if (VIEWS[page] === 'library') renderGrid()
  if (page === 'wheel') wheel.refresh()
  if (page === 'random') $('rscope').textContent = viewLabel()
  if (page === 'more') scores.flush()?.catch(() => {}).then(renderLibState)
  $('quick').hidden = $('upload').hidden = VIEWS[page] !== 'library'
  renderLibState()
  scrollTo(0, 0)
}

let toastTimer
function toast(text) {
  $('toast').textContent = text
  $('toast').hidden = false
  clearTimeout(toastTimer)
  toastTimer = setTimeout(() => { $('toast').hidden = true }, 3500)
}

const wheel = initWheel({ getExport: () => state.lib?.export, toast, drawFrom: group => drawRandom({ kinds: ['image', 'video'], groups: [group], smart: true }) })

function drawRandom(spec) {
  const node = random.begin(state.folder, spec)
  if (node) openNode(node)
  else toast('Keine passenden Einträge.')
}

const needsPc = mode => /smart|groups/.test(mode)
const noPcReason = () => state.lib === undefined ? 'Die Daten vom PC werden noch geladen.' : 'Smart und Gruppen gibt es nur mit den Daten vom PC.'
const savedGroups = () => { try { return JSON.parse(store.get('mv-groups')) ?? {} } catch { return {} } }

// mode: normal|smart (the grid as last shown, with its filter and search), all|allsmart (images and videos),
// groups (sheet), quick (the header's dice: smart as soon as the PC's data is there)
async function startRandom(mode) {
  if (needsPc(mode) && !state.lib?.export) return toast(noPcReason())
  const both = ['image', 'video']
  let spec = mode.startsWith('all') ? { kinds: both, smart: mode === 'allsmart' } : { kinds: both, nodes: gridEntries(), smart: mode !== 'normal' }
  if (mode === 'groups') {
    const r = await chooseGroups({
      title: 'Gruppen-Zufall', groups: state.lib.export.groups ?? [], types: true,
      chosen: savedGroups().groups, chosenTypes: savedGroups().types,
      actions: [{ id: 'normal', label: '🎲 Zufall' }, { id: 'smart', label: '⚖️ Smart', primary: true }],
    })
    if (!r) return
    store.set('mv-groups', JSON.stringify({ groups: r.groups, types: r.types }))
    spec = { kinds: r.types, groups: r.groups, smart: r.action === 'smart' }
  }
  drawRandom(spec)
}

// Everything that says whether the PC's data is there: hint above the grid, random buttons, "Mehr"
function renderLibState() {
  $('lib-hint').hidden = !state.lib || !!state.lib.export
  for (const b of document.querySelectorAll('[data-random]')) b.setAttribute('aria-disabled', String(needsPc(b.dataset.random) && !state.lib?.export))
  $('rhint').textContent = state.lib?.export ? 'Smart zieht öfter, was einen hohen Score hat oder lange nicht dran war. Aussortiertes kommt nie.' : noPcReason()
  const left = scores.unsent()
  $('more-unsent').hidden = !left
  $('more-unsent').textContent = `${plural(left, 'Bewertung oder Aufruf wartet', 'Bewertungen und Aufrufe warten')} noch auf die Übertragung zu MEGA.`
  $('more-info').textContent = state.lib === undefined ? 'Wird geladen …'
    : state.lib?.export
      ? `Mit MediaVault verbunden${state.lib.cached ? ' (gespeicherter Stand, aktualisiere …)' : ''} · Theme vom PC: ${THEMES[document.documentElement.dataset.theme]}`
    : state.lib ? 'Die Daten vom PC konnten nicht geladen werden.'
    : 'Dieser Ordner gehört zu keiner MediaVault-Config. Score, Smart-Zufall und Gruppen sind hier aus.'
}

$('s-lib').onclick = e => {
  const { page, action, random } = e.target.closest('[data-page], [data-action], [data-random]')?.dataset ?? {}
  if (page) showPage(page)
  else if (random) startRandom(random)
  else if (action === 'upload') pickFiles()
  else if (action === 'refresh') refresh()
  else if (action === 'reload') loadLibrary(state.folder)
  else if (action === 'folder') showFolders()
  else if (action === 'logout') doLogout()
}

// ---- grid ----
const observer = new IntersectionObserver(items => {
  for (const it of items) {
    if (!it.isIntersecting) continue
    observer.unobserve(it.target)
    it.target.seen = true
    enqueue(it.target)
  }
}, { rootMargin: '200px' })
const queue = []
let running = 0

function enqueue(tile) {
  if (tile.queued) return
  tile.queued = true
  queue.push(tile)
  pump()
}

function pump() {
  while (running < 2 && queue.length) {
    const tile = queue.shift()
    tile.queued = false
    if (!tile.isConnected) continue
    running++
    loadTile(tile).finally(() => { running--; pump() })
  }
}

function setThumb(tile, blob) {
  const url = URL.createObjectURL(blob)
  thumbUrls.push(url)
  const img = new Image()
  img.alt = '' // the tile itself has the name
  img.onerror = () => { if (tile.isConnected) placeholder(tile, mediaKind(tile.node.name) === 'video' ? '▶' : '⚠') }
  img.src = url
  tile.thumb.replaceChildren(img)
}

function placeholder(tile, symbol) {
  const ph = document.createElement('div')
  ph.className = 'ph'
  const b = document.createElement('b')
  b.textContent = symbol
  const t = document.createElement('span')
  t.className = 'pt'
  ph.append(b, t)
  tile.thumb.replaceChildren(ph)
  refreshTile(tile)
}

async function loadTile(tile) {
  const node = tile.node
  const fallback = mediaKind(node.name) === 'video' ? '▶' : '⚠'
  try {
    const e = epoch()
    const name = scores.item(node)?.thumb // the PC's preview spares downloading the video
    const dataDir = state.lib?.dataDir
    const pc = name && dataDir && await exportThumb(dataDir, name, node).catch(() => null)
    if (e !== epoch() || !tile.isConnected) return
    if (pc) { tile.pcThumb = true; return setThumb(tile, pc) }
    const cached = await cachedThumb(node).catch(() => null)
    if (e !== epoch() || !tile.isConnected) return
    if (cached) return setThumb(tile, cached)
    if (!showsAsImage(node.name)) return placeholder(tile, '▶')
    const blob = await getFile(node, undefined, undefined, { keep: false })
    if (e !== epoch() || !tile.isConnected) return // logged out meanwhile: do not refill the caches
    setThumb(tile, await makeThumb(node, blob))
  } catch {
    if (tile.isConnected) placeholder(tile, fallback)
  }
}

// title, score badge and group of a tile (without MediaVault data: file name only)
function refreshTile(tile) {
  const title = scores.title(tile.node), it = scores.item(tile.node)
  tile.ttl.textContent = title
  tile.thumb.querySelector('.pt')?.replaceChildren(title)
  tile.badge.hidden = !it
  if (it) {
    tile.badge.textContent = it.score
    tile.badge.dataset.tier = scoreTier(it.score)
  }
  tile.grp.textContent = it?.group ?? ''
  tile.setAttribute('aria-label', [title, it && `Score ${it.score}`, it?.group].filter(Boolean).join(', '))
}
scores.onChange(node => {
  const tile = state.tiles.get(node)
  if (tile) refreshTile(tile)
  // a rating can move the item into or out of the shown list
  if (inGrid(node) !== state.entries.includes(node)) renderGrid()
  renderRating()
  renderPosition()
})
let searchTimer
$('search').oninput = () => { clearTimeout(searchTimer); searchTimer = setTimeout(renderGrid, 150) }

const gridTab = () => store.get('mv-tab') === 'video' ? 'video' : 'image'
const gridSort = () => ['name', 'score', 'watched'].includes(store.get('mv-sort')) ? store.get('mv-sort') : 'date'
// images and videos are never mixed in one grid, like the desktop app; sorted-out items only show when chosen
const OUT = 'out', GROUP = 'group:' // values of #filter; a group is GROUP + its name
const query = () => $('search').value.trim().toLowerCase()
function inGrid(n) {
  const it = scores.item(n), filter = $('filter').value
  return mediaKind(n.name) === gridTab() && sortedOut(it) === (filter === OUT)
    && (!filter.startsWith(GROUP) || it?.group === filter.slice(GROUP.length))
    && `${scores.title(n)} ${it?.group ?? ''}`.toLowerCase().includes(query())
}
// While the viewer is open the order stays as it is: views and ratings would otherwise move the neighbours around.
function gridEntries() {
  const media = collectMedia(state.folder)
  if (shown) {
    const there = new Set(media), known = new Set(state.order)
    state.order = [...state.order.filter(n => there.has(n)), ...media.filter(n => !known.has(n))]
  } else state.order = sortEntries(media, gridSort(), scores.title, scores.item)
  return state.order.filter(inGrid)
}

// "Videos · Berge · „see“ (12)": what "Ansicht" draws from
function viewLabel() {
  const filter = $('filter').selectedOptions[0]
  const parts = [gridTab() === 'image' ? 'Bilder' : 'Videos', filter?.value && filter.text, query() && `„${$('search').value.trim()}“`]
  return `${parts.filter(Boolean).join(' · ')} (${gridEntries().length})`
}

function renderFilter() {
  const sel = $('filter'), keep = sel.value
  const groups = (state.lib?.export?.groups ?? []).map(g => new Option(g, GROUP + g))
  sel.replaceChildren(new Option('Alle Gruppen', ''), ...groups, new Option('Aussortiert (Score ≤ 20)', OUT))
  sel.value = keep
  if (sel.selectedIndex < 0) sel.value = ''
}

function renderGrid() {
  observer.disconnect()
  queue.length = 0
  thumbUrls.forEach(URL.revokeObjectURL)
  thumbUrls = []
  const tab = gridTab(), sort = gridSort()
  state.entries = gridEntries()
  if (shown) { // the viewer stays on its item while the list changes behind it
    const i = state.entries.indexOf(shown)
    current = i < 0 ? Math.min(current, state.entries.length) : i
  }
  $('lib-icon').textContent = tab === 'image' ? '🖼️' : '🎬'
  $('lib-title').textContent = tab === 'image' ? 'Bilder' : 'Videos'
  $('lib-count').textContent = state.entries.length
  $('sort').value = sort
  $('lib-msg').hidden = state.entries.length > 0
  $('lib-msg').textContent = query() || $('filter').value.startsWith(GROUP) ? 'Nichts gefunden.' : $('filter').value === OUT ? 'Nichts aussortiert.' : `Keine ${tab === 'image' ? 'Bilder' : 'Videos'} in diesem Ordner.`
  state.tiles = new Map()
  $('grid').replaceChildren(...state.entries.map((node, i) => {
    const tile = document.createElement('button')
    tile.className = 'tile'
    tile.node = node
    const part = (cls, tag = 'span') => Object.assign(document.createElement(tag), { className: cls })
    tile.thumb = part('thumb')
    tile.ttl = part('ttl')
    tile.badge = part('badge')
    tile.grp = part('grp')
    tile.append(tile.thumb, tile.ttl, tile.badge, tile.grp)
    refreshTile(tile)
    tile.onclick = () => openViewer(i)
    state.tiles.set(node, tile)
    observer.observe(tile)
    return tile
  }))
}

// ---- upload ----
// After "Hinzufügen" iOS first copies (from iCloud, if needed) and converts videos; no code runs until it hands
// the files over, so say so instead of showing nothing. 'cancel' hides it again where Safari supports it.
// Uploads run one after another into the library's top folder; files picked while one runs join the queue.
const uploads = { items: [], done: 0, sent: 0, running: false, skipped: [], failed: [], doubles: [], ctrl: null }
const resetUploads = () => Object.assign(uploads, { done: 0, sent: 0, skipped: [], failed: [], doubles: [] })

// text: null hides the bar. The bar stays below the header, so it is in sight wherever the grid is scrolled to.
function uploadBar(text, { running = false, retry = false, error = false } = {}) {
  $('upbar').hidden = text === null
  $('up-msg').textContent = text ?? ''
  $('upbar').classList.toggle('bad', error)
  $('uprog').hidden = $('up-keep').hidden = !running
  $('up-retry').hidden = !retry
  $('up-stop').textContent = running ? 'Abbrechen' : 'Schließen'
}

function pickFiles() {
  if (!uploads.running) {
    resetUploads()
    uploadBar('Das Gerät bereitet die Auswahl vor … bei Videos kann das eine Weile dauern.')
  }
  $('pick').click()
}
$('pick').oncancel = () => { if (!uploads.running) uploadBar(null) }
$('up-stop').onclick = () => {
  if (uploads.running) uploads.ctrl.abort()
  else { resetUploads(); uploadBar(null) }
}
$('up-retry').onclick = () => {
  uploads.items.push(...uploads.failed.map(f => ({ ...f.item, tries: 0 })))
  resetUploads()
  runQueue()
}

$('pick').onchange = () => {
  const files = [...$('pick').files]
  $('pick').value = ''
  uploads.skipped.push(...files.filter(f => !mediaKind(f.name)).map(f => f.name))
  // the library's top folder, also while its export is still loading
  const folder = findLibrary(state.folder)?.root ?? state.folder
  uploads.items.push(...files.filter(f => mediaKind(f.name)).map(file => ({ file, folder })))
  if (!uploads.running) runQueue()
}

// iOS halts a web app in the background: an upload cannot go on there. The screen stays on while
// uploading, and a file cut off by leaving the app starts again once the app is back in front.
let wake = null
async function keepAwake() {
  if (uploads.running && !document.hidden) wake = await navigator.wakeLock?.request('screen').catch(() => null)
}
document.addEventListener('visibilitychange', keepAwake)
let hiddenAt = 0
document.addEventListener('visibilitychange', () => {
  if (document.hidden) hiddenAt = Date.now()
  else if (hiddenAt && reloadOnReturn(Date.now() - hiddenAt, $('s-lib').hidden || $('sheet').open || uploads.running || uploads.failed.length > 0 || shown != null)) {
    keepPlace()
    location.reload()
  }
})
// Starting over is the only refresh that also finds new files after iOS cut megajs's connection, see reloadOnReturn
function refresh() {
  if (uploads.running || uploads.failed.length) return toast('Aktualisieren geht erst, wenn der Upload erledigt ist.')
  if (!navigator.onLine) return toast('Keine Verbindung.')
  keepPlace()
  location.reload()
}

// Pull down to refresh: iOS has no such gesture for apps on the home screen (navigator.standalone exists only there);
// every browser that has its own keeps it.
const PULL = 80
let pullFrom = null
function pull(distance) {
  $('pull').hidden = distance <= 10
  $('pull').classList.toggle('ready', distance >= PULL)
  $('pull').style.setProperty('--pull', Math.min(1, distance / PULL))
}
if (navigator.standalone) {
  const at = e => ({ x: e.touches[0].clientX, y: e.touches[0].clientY })
  const moved = e => {
    const { x, y } = at(e)
    return Math.abs(x - pullFrom.x) > y - pullFrom.y ? 0 : y - pullFrom.y
  }
  $('s-lib').addEventListener('touchstart', e => {
    pullFrom = e.touches.length === 1 && scrollY <= 0 && !e.target.closest('textarea, #nav') ? at(e) : null
    pull(0)
  }, { passive: true })
  $('s-lib').addEventListener('touchmove', e => {
    if (pullFrom && (e.touches.length > 1 || scrollY > 0)) pullFrom = null
    pull(pullFrom ? moved(e) : 0)
  }, { passive: true })
  $('s-lib').addEventListener('touchend', () => {
    const go = pullFrom && $('pull').classList.contains('ready')
    pullFrom = null
    pull(0)
    if (go) refresh()
  }, { passive: true })
  $('s-lib').addEventListener('touchcancel', () => { pullFrom = null; pull(0) }, { passive: true })
}
const inFront = () => new Promise(resolve => {
  if (!document.hidden) return resolve()
  document.addEventListener('visibilitychange', function back() {
    if (document.hidden) return
    document.removeEventListener('visibilitychange', back)
    resolve()
  })
})

async function runQueue() {
  const gen = epoch()
  uploads.running = true
  const stop = uploads.ctrl = new AbortController()
  const gone = () => gen !== epoch() || !state.folder
  keepAwake()
  const prog = $('uprog')
  const say = text => uploadBar(text, { running: true })
  try {
    const knownBy = new Map() // target folder -> its content; files can be queued for more than one library
    while (uploads.items.length) {
      if (gone() || stop.signal.aborted) break
      const item = uploads.items.shift()
      const { file: f, folder } = item
      // the whole library, not only the open folder: the same picture elsewhere counts too
      if (!knownBy.has(folder)) knownBy.set(folder, knownContent(collectMedia(folder)))
      const known = knownBy.get(folder)
      // counted anew on every update, files picked meanwhile raise the total
      const label = () => {
        const total = uploads.done + 1 + uploads.items.length
        return `${total > 1 ? `${uploads.done + 1}/${total}: ` : ''}${f.name} (${Math.max(1, Math.round(f.size / 1e6))} MB)`
      }
      say(`Lese ${label()} …`)
      prog.value = 0
      const progress = (l, t) => {
        prog.value = t ? l / t : 0
        if (!stop.signal.aborted) say(`Lade hoch ${label()} – ${Math.round(prog.value * 100)}\u00A0%`)
      }
      try {
        if (await upload(folder, f, progress, known, stop.signal)) uploads.sent++
        else uploads.doubles.push(f.name)
        if (gone()) break
      } catch (e) {
        if (gone() || stop.signal.aborted) break
        console.error(f.name, e)
        if ((item.tries = (item.tries ?? 0) + 1) < 3) { // most likely cut off in the background or by a network drop
          const wait = () => say(navigator.onLine ? `Gleich neuer Versuch: ${label()}` : 'Warte auf Verbindung …')
          wait()
          await retryPause(3000 * item.tries, { online: () => { wait(); return navigator.onLine }, cancelled: () => gone() || stop.signal.aborted })
          await inFront()
          if (gone() || stop.signal.aborted) break
          uploads.items.unshift(item)
          continue
        }
        uploads.failed.push({ item, why: errorText(e, navigator.onLine) })
      }
      uploads.done++
    }
  } finally {
    uploads.running = false
    wake?.release().catch(() => {})
    wake = null
  }
  if (gone()) {
    uploads.items.length = 0
    resetUploads()
    uploadBar(null)
    return
  }
  const { skipped, doubles, failed, sent } = uploads
  const summary = sent ? `${plural(sent, 'Datei', 'Dateien')} hochgeladen` : 'Nichts hochgeladen'
  renderGrid()
  if (stop.signal.aborted) {
    uploads.items.length = 0
    resetUploads()
    uploadBar(null)
    return toast(`Upload abgebrochen. ${summary}.`)
  }
  toast(`${summary}.`)
  const parts = []
  if (skipped.length) parts.push(`Übersprungen (Format kennt MediaVault nicht): ${skipped.join(', ')}`)
  if (doubles.length) parts.push(`Schon vorhanden, nicht hochgeladen: ${doubles.join(', ')}`)
  if (failed.length) parts.push(`Nicht hochgeladen: ${failed.map(f => `${f.item.file.name} (${f.why})`).join(', ')}`)
  if (!parts.length) return uploadBar(null)
  uploadBar(`${summary}. ${parts.join('. ')}.`, { retry: failed.length > 0, error: failed.length > 0 })
  uploads.done = uploads.sent = 0 // `failed` stays for "Erneut versuchen"
  uploads.skipped = []; uploads.doubles = []
}

// ---- viewer ----
let current = -1
let viewUrl = null
let token = 0
let ctrl = null // aborts the download of the item the viewer left
const viewportScale = () => window.visualViewport?.scale ?? 1
const gestures = createViewerGestures()
const touchCtx = e => ({
  onFoot: Boolean(e.target?.closest?.('#vfoot')),
  onButton: Boolean(e.target?.closest?.('button')),
  scale: viewportScale(),
})

function clearMedia() {
  const v = $('vmedia').querySelector('video')
  $('vmedia').replaceChildren()
  if (v) { v.onerror = null; v.pause(); v.removeAttribute('src'); v.load() }
  stopStream()
  if (viewUrl) URL.revokeObjectURL(viewUrl)
  viewUrl = null
}

function openViewer(i) {
  if (i < 0 || i >= state.entries.length) return
  current = i
  openNode(state.entries[i])
}

// "3 / 18" and the arrows; in a random session "Nochmal" takes the place of counter and next arrow
function renderPosition() {
  if (!shown) return
  const inSession = random.active()
  $('again').hidden = !inSession
  $('vcount').hidden = $('vnext').hidden = inSession
  const at = state.entries.indexOf(shown)
  $('vcount').textContent = at < 0 ? '' : `${at + 1} / ${state.entries.length}`
  $('vprev').disabled = inSession ? !random.hasPrev() : current <= 0
  $('vnext').disabled = at < 0 ? current >= state.entries.length : at >= state.entries.length - 1
}

// left/right: the neighbour in the grid, or in the random history (left = next pick, right = previous one)
function step(d) {
  // a shown item that left the list: its old position now holds the next one
  if (!random.active()) return openViewer(current + d - (d > 0 && state.entries[current] !== shown ? 1 : 0))
  const node = d > 0 ? random.next() : random.prev()
  if (node) openNode(node)
}

let shown = null // node in the viewer
let opener = null // what had the focus before the viewer opened

function viewerError(text, retry) {
  $('vwait').hidden = $('vprog').hidden = true
  $('vmsg-text').textContent = text
  $('vretry').hidden = !retry
  $('vmsg').hidden = false
}
$('vretry').onclick = () => openNode(shown)

// The grid's preview (if loaded) and a spinner until the picture or the first frame is there
function showWaiting(node) {
  const src = state.tiles.get(node)?.thumb.querySelector('img')?.src
  $('vthumb').hidden = !src
  if (src) $('vthumb').src = src
  $('vwait').hidden = false
}

async function openNode(node) {
  shown = node
  const me = ++token
  ctrl?.abort()
  ctrl = new AbortController()
  clearMedia()
  gestures.reset(viewportScale())
  if ($('viewer').hidden) {
    opener = document.activeElement
    $('viewer').hidden = false
    $('s-lib').inert = true // the library behind is out of reach for keyboard and VoiceOver
    document.documentElement.classList.add('viewing')
    $('viewer').focus({ preventScroll: true })
  }
  $('vmsg').hidden = true
  showWaiting(node)
  renderPosition()
  chrome(true)
  // viewing on the phone counts, but only what could be seen
  const ready = () => {
    if (me !== token) return
    $('vwait').hidden = true
    scores.record(node, 'view')
  }
  $('vbar').hidden = showsAsImage(node.name)
  syncViewerRating()
  $('vseek').value = 0
  $('vtime').textContent = $('vdur').textContent = '0:00'
  $('vprog').hidden = false
  $('vprog').value = 0
  try {
    // a large video is streamed: whole in memory it gets the page killed by iOS
    const stream = !showsAsImage(node.name) && node.size > STREAM_MIN && streamUrl(node)
    const blob = stream ? null : await getFile(node, (l, t) => { if (me === token) $('vprog').value = t ? l / t : 0 }, ctrl.signal)
    if (me !== token) return
    viewUrl = blob && URL.createObjectURL(blob)
    let el
    if (!showsAsImage(node.name)) {
      el = document.createElement('video')
      el.playsInline = true // own control bar (#vbar) instead of the iOS one
      el.loop = store.get('mv-loop') === '1' // native loop restarts without a gap
      el.defaultPlaybackRate = el.playbackRate = speed()
      el.onplay = el.onpause = () => { chrome(true); syncBar() }
      el.ontimeupdate = syncBar
      el.preload = 'auto'
      el.onwaiting = () => { $('vthumb').hidden = true; $('vwait').hidden = false }
      el.onplaying = el.oncanplay = el.onseeked = () => { $('vwait').hidden = true }
      el.onerror = () => {
        if (!el.isConnected) return
        const lost = el.error?.code === MediaError.MEDIA_ERR_NETWORK || !navigator.onLine || (stream && streamFailed())
        viewerError(lost ? 'Die Verbindung wurde unterbrochen.' : 'Dieses Format kann das Gerät nicht abspielen.', lost)
      }
    } else {
      el = new Image()
      el.alt = scores.title(node)
      el.onload = ready
      el.onerror = () => { if (el.isConnected) viewerError('Dieses Bild kann das Gerät nicht anzeigen.') }
    }
    // a tiny seek makes iOS paint the first frame instead of a black box before play is tapped
    // (a '#t=' fragment on the blob URL breaks loading in Safari)
    if (el.tagName === 'VIDEO') el.onloadedmetadata = () => { el.currentTime = 0.001; syncBar(); ready() }
    el.src = stream || viewUrl
    $('vmedia').replaceChildren(el)
    $('vprog').hidden = true
    if (el.tagName === 'VIDEO' && blob) {
      try { // a failing thumbnail must not hide the shown video
        if (!state.tiles.get(node)?.pcThumb && !(await cachedThumb(node))) { // the PC's preview stays
          const t = await makeThumb(node, blob)
          if (state.tiles.get(node)?.isConnected) setThumb(state.tiles.get(node), t)
        }
      } catch {}
    }
  } catch (e) {
    if (me !== token || e?.name === 'AbortError') return
    viewerError(isNetworkError(e) || !navigator.onLine ? 'Keine Verbindung. Die Datei ist noch nicht geladen.' : 'Konnte die Datei nicht laden.', true)
  }
}

function closeViewer() {
  const last = shown
  shown = null
  random.end()
  token++
  ctrl?.abort()
  clearMedia()
  gestures.reset(viewportScale())
  showRating(null)
  $('viewer').hidden = true
  $('s-lib').inert = false
  document.documentElement.classList.remove('viewing')
  if (state.stale && state.folder) { state.stale = false; renderGrid() }
  const tile = VIEWS[state.page] === 'library' && state.tiles.get(last)
  ;(tile || opener)?.focus?.()
  opener = null
}

// ---- video bar ----
const video = () => $('vmedia').querySelector('video')
const fmt = t => Number.isFinite(t) ? `${Math.floor(t / 60)}:${String(Math.floor(t % 60)).padStart(2, '0')}` : '0:00'
let scrubbing = false
function syncBar() {
  const v = video()
  if (!v) return
  $('vplay').textContent = v.paused ? '▶\uFE0E' : '❚❚'
  $('vplay').setAttribute('aria-label', v.paused ? 'Abspielen' : 'Pause')
  $('vtime').textContent = fmt(v.currentTime)
  $('vdur').textContent = fmt(v.duration)
  if (!scrubbing) $('vseek').value = v.duration ? Math.round(v.currentTime / v.duration * 1000) : 0
  $('vseek').style.setProperty('--p', $('vseek').value / 10 + '%')
}
$('vplay').onclick = () => { const v = video(); if (v) v.paused ? v.play().catch(() => {}) : v.pause() }
const skip = d => { const v = video(); if (v?.duration) v.currentTime = Math.min(Math.max(0, v.currentTime + d), v.duration) }
$('vback').onclick = () => skip(-10)
$('vfwd').onclick = () => skip(10)
$('vseek').oninput = () => {
  const v = video()
  scrubbing = true
  if (v?.duration) v.currentTime = $('vseek').value / 1000 * v.duration
  chrome(true)
  syncBar()
}
$('vseek').onchange = () => { scrubbing = false }

// Close button, rating panel and video bar hide 3 s into playback of a video; a tap on the viewer toggles them
// (images never hide on their own), paused keeps them shown.
let idleTimer
function chrome(show) {
  clearTimeout(idleTimer)
  $('viewer').classList.toggle('idle', !show)
  const v = $('vmedia').querySelector('video')
  if (show && v && !v.paused) idleTimer = setTimeout(() => $('viewer').classList.add('idle'), 3000)
}
// a mouse or trackpad and the keyboard bring hidden controls back too
$('viewer').addEventListener('pointermove', e => { if (e.pointerType !== 'touch') chrome(true) })
$('viewer').addEventListener('focusin', () => chrome(true))
$('viewer').addEventListener('touchstart', e => gestures.onTouchStart(e, touchCtx(e)), { passive: true })
$('viewer').addEventListener('touchmove', e => gestures.onTouchMove(e, { scale: viewportScale() }), { passive: true })
$('viewer').addEventListener('touchend', e => {
  const action = gestures.onTouchEnd(e, touchCtx(e))
  if (action?.type === 'keep-chrome') chrome(true)
  else if (action?.type === 'toggle-chrome') chrome($('viewer').classList.contains('idle'))
  else if (action?.type === 'swipe') step(action.dir)
}, { passive: true })
$('viewer').addEventListener('touchcancel', e => gestures.onTouchCancel(e), { passive: true })
$('viewer').addEventListener('gesturestart', () => gestures.onGestureStart(), { passive: true })
$('viewer').addEventListener('gesturechange', () => gestures.onGestureChange(), { passive: true })
$('viewer').addEventListener('gestureend', () => gestures.onGestureEnd(), { passive: true })
window.visualViewport?.addEventListener('resize', () => {
  if (!$('viewer').hidden) gestures.onViewportScale(viewportScale())
})
$('close').onclick = closeViewer
$('vprev').onclick = () => step(-1)
$('vnext').onclick = () => step(1)
$('vdel').onclick = async () => {
  const node = shown
  if (!node || !confirm(`„${scores.title(node)}“ löschen? Es landet im MEGA-Papierkorb und verschwindet auch am PC.`)) return
  $('vdel').disabled = true
  toast('Wird gelöscht …')
  try {
    await trash(node)
    random.drop(node)
    renderGrid() // moves `current` to the item after the deleted one
    if (shown === node) { // not when the user has gone on meanwhile
      const next = random.active() ? random.again() : state.entries[Math.min(current, state.entries.length - 1)]
      if (!next) closeViewer()
      else if (random.active()) openNode(next)
      else openViewer(state.entries.indexOf(next))
    } else renderPosition()
    toast('In den MEGA-Papierkorb verschoben.')
  } catch (e) {
    console.error('delete failed', e)
    toast(`„${scores.title(node)}“ wurde nicht gelöscht${isNetworkError(e) ? ': keine Verbindung' : ''}.`)
  } finally {
    $('vdel').disabled = false
  }
}
$('again').onclick = () => {
  const node = random.again()
  if (node) openNode(node)
}
const showLoop = () => $('loop').setAttribute('aria-pressed', String(store.get('mv-loop') === '1'))
$('loop').onclick = () => {
  store.set('mv-loop', store.get('mv-loop') === '1' ? '0' : '1')
  showLoop()
  const v = $('vmedia').querySelector('video')
  if (v) v.loop = store.get('mv-loop') === '1'
}
showLoop()
const SPEEDS = [1, 1.5, 2]
const speed = () => (SPEEDS.includes(Number(store.get('mv-speed'))) ? Number(store.get('mv-speed')) : 1)
const showSpeed = () => {
  $('speed').textContent = `${String(speed()).replace('.', ',')}×`
  $('speed').setAttribute('aria-pressed', String(speed() !== 1))
}
$('speed').onclick = () => {
  store.set('mv-speed', String(SPEEDS[(SPEEDS.indexOf(speed()) + 1) % SPEEDS.length]))
  showSpeed()
  const v = $('vmedia').querySelector('video')
  if (v) v.defaultPlaybackRate = v.playbackRate = speed()
}
showSpeed()
document.addEventListener('keydown', e => {
  if ($('viewer').hidden || e.target.id === 'rval') return // arrows move the cursor in the number field
  if (e.key === 'ArrowRight') step(1)
  else if (e.key === 'ArrowLeft') step(-1)
  else if (e.key === 'Escape') closeViewer()
})

// ---- forms and buttons ----
$('retry').onclick = start
function loginError(err) {
  const m = err?.message || String(err)
  if (/ENOENT|EKEY|invalid/i.test(m)) return 'E-Mail oder Passwort falsch.'
  if (/EMFAREQUIRED/.test(m)) return 'Bitte 2FA-Code eingeben.'
  return `${errorText(err, navigator.onLine)}. Bitte gleich noch einmal versuchen.`
}
$('show-pw').onchange = e => { $('password').type = e.target.checked ? 'text' : 'password' }
$('login-form').onsubmit = async e => {
  e.preventDefault()
  $('login-msg').textContent = ''
  const btn = $('login-form').querySelector('button')
  btn.disabled = true
  btn.textContent = 'Anmelden …'
  try {
    state.storage = await login($('email').value.trim(), $('password').value, $('code').value.trim())
    $('password').value = ''
    afterLogin()
  } catch (err) {
    console.error('login failed', err)
    $('login-msg').textContent = loginError(err)
  } finally {
    btn.textContent = 'Anmelden'
    btn.disabled = false
  }
}
$('sort').onchange = () => {
  store.set('mv-sort', $('sort').value)
  renderGrid()
}
$('filter').onchange = renderGrid
async function doLogout() {
  if (!confirm('Abmelden?\n\nDeine Dateien bei MEGA und am PC bleiben. Von diesem Gerät verschwinden nur die Anmeldung und die zwischengespeicherten Kopien.'
    + (uploads.running ? '\n\nDer laufende Upload wird abgebrochen.' : ''))) return
  // at most 5 s: a stalled upload must not block the logout
  await Promise.race([scores.flushAll().catch(() => {}), new Promise(r => setTimeout(r, 5000))])
  const left = scores.unsent()
  if (left && !confirm(`${plural(left, 'Bewertung oder Aufruf ist', 'Bewertungen und Aufrufe sind')} noch nicht bei MEGA und beim Abmelden verloren. Trotzdem abmelden?`)) return
  // stop work that would refill the caches
  libToken++
  clearLibRetry()
  scores.activate(null)
  queue.length = 0
  uploads.items.length = 0
  uploads.ctrl?.abort()
  observer.disconnect()
  closeViewer()
  try { await state.storage?.close?.() } catch {}
  try { await logout() } catch (e) { console.warn('logout failed', e) }
  document.documentElement.classList.remove('viewing')
  state.storage = state.folder = state.lib = null
  show('s-login')
}
$('offline-logout').onclick = doLogout
$('folder-cancel').onclick = () => show('s-lib')
$('slow-reload').onclick = () => location.reload()
start()

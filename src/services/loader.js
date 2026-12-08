// Loads everything a signed-in user's pages need from the API, and keeps it live.
//
// On the first navigation after sign-in (or a page reload):
//   1. GET /auth/me checks the session against the database, so a deactivated
//      account or a changed role takes effect at once.
//   2. In parallel: reference data (courses, rules, staff directory, content), and
//      the student's own record or the staff dashboard, plus today's meetings.
// Afterwards it refreshes every 30 seconds while the tab is visible, and when the
// tab comes back into view. Each refresh sends the last ETag, so when nothing has
// changed the server answers 304 Not Modified and the page is not re-rendered.
//
// Warm start: the last copy of each of these responses is kept in local storage
// (see api.js). On a reload with a full set of copies, the pages render from them at
// once while the session check and a conditional refresh run in the background. A
// rejected session still signs the user out (api.js whenSignedOut).

import { reactive } from 'vue'
import { api, cachedCopy, updateSessionUser } from './api'
import { applyReference } from '../data/reference'
import { STAFF_EVENTS } from '../data/staff'
import { useAuthStore } from '../stores/auth'
import { useStaffStore } from '../stores/staff'
import { useStudentStore } from '../stores/student'

const REFRESH_MS = 30_000

export const boot = reactive({ ready: false, loading: false, error: '' })
let verified = false
let timer = null
let inflight = null

async function pull(path, apply, onlyIfChanged) {
  const { data, changed } = await api.fresh(path)
  if (changed || !onlyIfChanged) apply(data)
}

// Each response the signed-in user's pages need, and where it goes. Reference data
// comes first: the student and staff data are read against it.
function sources() {
  const auth = useAuthStore()
  const list = [['/reference', applyReference]]
  if (auth.role === 'student') {
    const store = useStudentStore()
    list.push(['/me/student', (d) => store.apply(d)])
  } else {
    const staff = useStaffStore()
    list.push(['/staff/bootstrap', (d) => staff.apply(d)])
    list.push(['/me/meetings', (d) => { STAFF_EVENTS[auth.user.staffId] = d }])
  }
  return list
}

function tasks(onlyIfChanged) {
  return sources().map(([path, apply]) => pull(path, apply, onlyIfChanged))
}

/** Render from the saved copies when there is one for every source. */
function warmStart() {
  const list = sources().map(([path, apply]) => [cachedCopy(path), apply])
  if (list.some(([data]) => data == null)) return false
  try {
    for (const [data, apply] of list) apply(data)
    return true
  } catch {
    return false // an old copy that no longer fits: load from the server instead
  }
}

async function revalidate() {
  try {
    await verifySession()
    if (useAuthStore().user) await Promise.all(tasks(true))
  } catch {
    /* keep showing the saved copy; the next refresh retries */
  }
}

async function verifySession() {
  const auth = useAuthStore()
  const me = await api.get('/auth/me')
  if (JSON.stringify(me) !== JSON.stringify(auth.user)) {
    auth.user = me
    updateSessionUser(me)
  }
  verified = true
}

/** Load the signed-in user's data (once per page load). Safe to call repeatedly. */
export function ensureData() {
  const auth = useAuthStore()
  if (!auth.user || boot.ready) return Promise.resolve()
  if (inflight) return inflight
  if (!verified && warmStart()) {
    boot.ready = true
    startLive()
    revalidate()
    return Promise.resolve()
  }
  boot.loading = true
  boot.error = ''
  inflight = (async () => {
    try {
      // The session check and the data downloads run side by side; if the check
      // finds a different role, load that role's data instead.
      const role = useAuthStore().role
      await Promise.all([verified ? null : verifySession(), ...tasks(false)])
      if (!useAuthStore().user) return
      if (useAuthStore().role !== role) await Promise.all(tasks(false))
      boot.ready = true
      startLive()
    } catch (err) {
      boot.error = err.message
    } finally {
      boot.loading = false
      inflight = null
    }
  })()
  return inflight
}

/** Re-read whatever changed on the server (no re-render when nothing did). */
export async function refresh() {
  if (!boot.ready || document.visibilityState === 'hidden') return
  try {
    await Promise.all(tasks(true))
  } catch {
    /* a failed background refresh keeps the last good data; the next one retries */
  }
}

function onVisible() {
  if (document.visibilityState === 'visible') refresh()
}

function startLive() {
  stopLive()
  timer = setInterval(refresh, REFRESH_MS)
  document.addEventListener('visibilitychange', onVisible)
}

function stopLive() {
  if (timer) clearInterval(timer)
  timer = null
  document.removeEventListener('visibilitychange', onVisible)
}

/** Forget everything loaded for the previous user (sign-out or expired session). */
export function resetData() {
  stopLive()
  verified = false
  boot.ready = false
  boot.error = ''
  useStudentStore().clear()
  useStaffStore().clear()
  for (const k of Object.keys(STAFF_EVENTS)) delete STAFF_EVENTS[k]
}

// Calls to the Disha backend (FastAPI). In development Vite forwards /api to
// http://localhost:8000 (see vite.config.js); set VITE_API_URL for a deployed backend.

const BASE = (import.meta.env.VITE_API_URL || '/api').replace(/\/$/, '')
const KEY = 'disha.session'
// Left over from the removed response cache: cleared once so old copies do not sit in storage.
const OLD_CACHE_KEY = 'disha.cache'

let token = null
let onSignedOut = () => {}
// The last response body per path for api.fresh, in memory only, so a background
// refresh can tell whether anything changed without re-rendering the page.
const lastBody = new Map()
// Short-lived copies of plain GETs (see api.cached): { at, data } or { promise }.
const recent = new Map()

export class ApiError extends Error {
  constructor(message, status, detail) {
    super(message)
    this.status = status
    this.detail = detail
  }
}

// ---------- Session (token and user), kept in this browser ----------

export function readSession() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || sessionStorage.getItem(KEY) || 'null')
    if (saved?.token && saved?.user) {
      token = saved.token
      return saved.user
    }
  } catch {
    /* storage unavailable or an old value: start signed out */
  }
  return null
}

export function saveSession(newToken, user, remember) {
  token = newToken
  // A new sign-in never reuses the previous user's cached data.
  forgetCache()
  try {
    localStorage.removeItem(KEY)
    sessionStorage.removeItem(KEY)
    ;(remember ? localStorage : sessionStorage).setItem(KEY, JSON.stringify({ token, user }))
  } catch {
    /* storage unavailable: signed in for this visit only */
  }
}

/** Store a refreshed copy of the signed-in user, keeping the token where it is. */
export function updateSessionUser(user) {
  try {
    for (const store of [localStorage, sessionStorage]) {
      const saved = JSON.parse(store.getItem(KEY) || 'null')
      if (saved?.token) store.setItem(KEY, JSON.stringify({ ...saved, user }))
    }
  } catch {
    /* storage unavailable: the new details last for this visit */
  }
}

export function clearSession() {
  token = null
  forgetCache()
  try {
    localStorage.removeItem(KEY)
    sessionStorage.removeItem(KEY)
  } catch {
    /* nothing to clear */
  }
}

/** Called when the server says the session is no longer valid. */
export function whenSignedOut(fn) {
  onSignedOut = fn
}

// ---------- Requests ----------

const ISO_DATE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}/
// The pages work with Date objects, so timestamps are turned into Dates as they arrive.
const revive = (_, value) => (typeof value === 'string' && ISO_DATE.test(value) ? new Date(value) : value)

// ---------- Change detection ----------

function forgetCache() {
  lastBody.clear()
  recent.clear()
}

try {
  localStorage.removeItem(OLD_CACHE_KEY)
} catch {
  /* storage unavailable: nothing to clear */
}

function messageFrom(detail, status) {
  if (typeof detail === 'string') return detail
  if (Array.isArray(detail)) return detail.map((d) => d.msg).filter(Boolean).join(' ') || 'The request was not valid.'
  if (detail?.message) return detail.message
  return status >= 500 ? 'The server had a problem. Try again in a minute.' : 'The request could not be completed.'
}

async function request(method, path, { body, form, raw, track } = {}) {
  const headers = {}
  if (token) headers.Authorization = `Bearer ${token}`
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  let res
  try {
    res = await fetch(BASE + path, {
      method, headers, body: form || (body !== undefined ? JSON.stringify(body) : undefined),
      // Live data is always read from the server.
      cache: track ? 'no-store' : 'default',
    })
  } catch {
    throw new ApiError('The server could not be reached. Check that the backend is running.', 0)
  }
  if (res.status === 401 && token && !path.startsWith('/auth/login')) {
    clearSession()
    onSignedOut()
  }
  if (raw && res.ok) return res.text()
  const text = await res.text()
  const same = track && res.ok && lastBody.get(path) === text
  let data = null
  try {
    data = text ? JSON.parse(text, revive) : null
  } catch {
    /* not JSON: handled below */
  }
  if (!res.ok) throw new ApiError(messageFrom(data?.detail, res.status), res.status, data?.detail)
  // Any successful write may change what a short-lived GET copy says.
  if (method !== 'GET') recent.clear()
  if (track) {
    lastBody.set(path, text)
    return { data, changed: !same }
  }
  return data
}

/** GET with a short-lived in-memory copy; concurrent callers share one request. */
function cached(path, ttl = 60_000) {
  const hit = recent.get(path)
  if (hit?.promise) return hit.promise
  if (hit && Date.now() - hit.at < ttl) return Promise.resolve(hit.data)
  const promise = request('GET', path).then(
    (data) => {
      if (recent.get(path)?.promise === promise) recent.set(path, { at: Date.now(), data })
      return data
    },
    (err) => {
      if (recent.get(path)?.promise === promise) recent.delete(path)
      throw err
    },
  )
  recent.set(path, { promise })
  return promise
}

export const api = {
  get: (path) => request('GET', path),
  /** GET of live data: { data, changed }. `changed` is false when the body matches the last read of this path. */
  fresh: (path) => request('GET', path, { track: true }),
  /** GET reused for `ttl` ms (default a minute); any POST, PUT or PATCH clears these copies. */
  cached,
  /** Drop the short-lived copy of one path (or all of them) so the next read goes to the server. */
  invalidate: (path) => (path ? recent.delete(path) : recent.clear()),
  post: (path, body) => request('POST', path, { body: body ?? {} }),
  put: (path, body) => request('PUT', path, { body }),
  patch: (path, body) => request('PATCH', path, { body }),
  upload: (path, fields) => {
    const form = new FormData()
    for (const [k, v] of Object.entries(fields)) form.append(k, v)
    return request('POST', path, { form })
  },
  text: (path) => request('GET', path, { raw: true }),
}

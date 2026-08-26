const SESSION_KEY = 'unisyn.session'

export function getSession() {
  try { return JSON.parse(localStorage.getItem(SESSION_KEY)) }
  catch { return null }
}

export function saveSession(session) {
  if (session) localStorage.setItem(SESSION_KEY, JSON.stringify(session))
  else localStorage.removeItem(SESSION_KEY)
}

export async function api(path, options = {}) {
  const session = getSession()
  const headers = new Headers(options.headers || {})
  if (session?.access_token) headers.set('Authorization', `Bearer ${session.access_token}`)
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json')
  let response
  try { response = await fetch(`/api${path}`, { ...options, headers }) }
  catch (error) {
    if (!options.method || options.method === 'GET') {
      const cached = await offlineGet(path)
      if (cached !== undefined) return { ...cached, _offline: true }
    }
    if (!options._syncing && isQueueable(path, options.method)) {
      await offlineQueue({ path, options: { method: options.method, body: options.body } })
      const body = options.body ? JSON.parse(options.body) : {}
      return { queued: true, card: body.card }
    }
    throw new Error('You appear to be offline. This action needs a connection.')
  }
  const payload = response.headers.get('content-type')?.includes('json')
    ? await response.json() : null
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) saveSession(null)
    throw new Error(payload?.message || `Request failed (${response.status})`)
  }
  if ((!options.method || options.method === 'GET') && payload) offlinePut(path, payload).catch(() => {})
  return payload
}

export function mediaUrl(path) {
  const token = getSession()?.access_token
  if (!path || !token) return null
  return `${path}?jwt=${encodeURIComponent(token)}`
}

function downloadFilename(response, fallback) {
  const disposition = response.headers.get('content-disposition') || ''
  const utf8 = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1]
  const plain = disposition.match(/filename="?([^";]+)"?/i)?.[1]
  const value = utf8 || plain
  if (!value) return fallback
  try { return decodeURIComponent(value) }
  catch { return value }
}

export async function downloadFile(path, fallback = 'unisyn-export') {
  const session = getSession()
  const headers = new Headers()
  if (session?.access_token) headers.set('Authorization', `Bearer ${session.access_token}`)

  let response
  try { response = await fetch(`/api${path}`, { headers }) }
  catch { throw new Error('You appear to be offline. Downloads need a connection.') }

  if (!response.ok) {
    const payload = response.headers.get('content-type')?.includes('json')
      ? await response.json() : null
    if (response.status === 401) saveSession(null)
    throw new Error(payload?.message || `Download failed (${response.status})`)
  }

  const filename = downloadFilename(response, fallback)
  const objectUrl = URL.createObjectURL(await response.blob())
  const link = document.createElement('a')
  link.href = objectUrl
  link.download = filename
  link.style.display = 'none'
  document.body.appendChild(link)
  link.click()
  link.remove()
  window.setTimeout(() => URL.revokeObjectURL(objectUrl), 60_000)
  return filename
}

const DB_NAME = 'unisyn-offline'

function offlineDb() {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open(DB_NAME, 1)
    request.onupgradeneeded = () => {
      request.result.createObjectStore('cache')
      request.result.createObjectStore('queue', { keyPath: 'id', autoIncrement: true })
    }
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
}

async function transaction(store, mode, operation) {
  const db = await offlineDb()
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, mode)
    const request = operation(tx.objectStore(store))
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
    tx.oncomplete = () => db.close()
  })
}

export function offlinePut(key, value) { return transaction('cache', 'readwrite', store => store.put(value, key)) }
export function offlineGet(key) { return transaction('cache', 'readonly', store => store.get(key)) }
function offlineQueue(value) { return transaction('queue', 'readwrite', store => store.add(value)) }
function isQueueable(path, method) { return method === 'POST' && (/^\/reviews\/batch/.test(path) || /^\/quiz\/\d+\/attempts/.test(path)) }

export async function syncOfflineQueue() {
  const db = await offlineDb()
  const rows = await new Promise((resolve, reject) => {
    const request = db.transaction('queue').objectStore('queue').getAll()
    request.onsuccess = () => resolve(request.result)
    request.onerror = () => reject(request.error)
  })
  for (const row of rows) {
    try {
      await api(row.path, { ...row.options, _syncing: true })
      await transaction('queue', 'readwrite', store => store.delete(row.id))
    } catch { break }
  }
  db.close()
  return rows.length
}

export async function resumableUpload(file, metadata = {}, onProgress = () => {}) {
  const fingerprint = `${file.name}:${file.size}:${file.lastModified}`
  const key = `unisyn.upload.${fingerprint}`
  let uploadId = localStorage.getItem(key)
  let offset = 0
  const headers = new Headers()
  const session = getSession()
  if (session?.access_token) headers.set('Authorization', `Bearer ${session.access_token}`)
  if (uploadId) {
    const status = await fetch(`/api/uploads/${uploadId}`, { method: 'HEAD', headers })
    if (status.ok) offset = Number(status.headers.get('Upload-Offset') || 0)
    else { localStorage.removeItem(key); uploadId = null }
  }
  if (!uploadId) {
    const created = await api('/uploads', { method: 'POST', body: JSON.stringify({
      ...metadata, filename: file.name, mimetype: file.type, size: file.size,
    }) })
    uploadId = created.upload_id
    localStorage.setItem(key, uploadId)
  }
  const chunkSize = 5 * 1024 * 1024
  while (offset < file.size) {
    const end = Math.min(file.size, offset + chunkSize)
    const chunkHeaders = new Headers(headers)
    chunkHeaders.set('Content-Type', 'application/offset+octet-stream')
    chunkHeaders.set('Tus-Resumable', '1.0.0')
    chunkHeaders.set('Upload-Offset', String(offset))
    const response = await fetch(`/api/uploads/${uploadId}`, {
      method: 'PATCH', headers: chunkHeaders, body: file.slice(offset, end),
    })
    const payload = response.headers.get('content-type')?.includes('json') ? await response.json() : null
    if (!response.ok) throw new Error(payload?.message || `Upload paused at ${Math.round(offset / file.size * 100)}%. Select the same file to resume.`)
    offset = Number(response.headers.get('Upload-Offset') || end)
    onProgress(Math.round(offset / file.size * 100))
    if (payload?.source_id) { localStorage.removeItem(key); return payload }
  }
  throw new Error('The upload completed but the server did not create a source.')
}

/** HTTP-клієнт до Laravel API: Sanctum-сесія, CSRF, єдина форма помилок. */

const BASE = '/api/v1'
const CSRF_URL = '/sanctum/csrf-cookie'

type Method = 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'

export class ApiError extends Error {
  status: number
  code: string
  details: Record<string, unknown>

  constructor(
    status: number,
    code: string,
    message: string,
    details: Record<string, unknown> = {},
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.details = details
  }
}

const MESSAGE_HTTP = 'Сервер відповів неочікувано. Спробуйте ще раз'
const MESSAGE_NETWORK = 'Немає зв’язку із сервером. Перевірте мережу й спробуйте ще раз'

let unauthorizedHandler: (() => void) | null = null
let unavailableHandler: (() => void) | null = null
let csrfReady: Promise<void> | null = null

/** Викликається на кожну 401 (сесія завершилась або її немає). */
export function onUnauthorized(cb: () => void): void {
  unauthorizedHandler = cb
}

/** Викликається на 503 `knowledge_unavailable` (сервіс знань недоступний). */
export function onServiceUnavailable(cb: () => void): void {
  unavailableHandler = cb
}

function xsrfToken(): string | null {
  const match = document.cookie.split('; ').find((c) => c.startsWith('XSRF-TOKEN='))
  return match ? decodeURIComponent(match.slice('XSRF-TOKEN='.length)) : null
}

async function refreshCsrf(): Promise<void> {
  try {
    await fetch(CSRF_URL, { credentials: 'same-origin', headers: { Accept: 'application/json' } })
  } catch {
    throw new ApiError(0, 'network_error', MESSAGE_NETWORK)
  }
}

/** Один запит CSRF-cookie на сторінку; після збою наступна спроба повторює його. */
function ensureCsrf(): Promise<void> {
  csrfReady ??= refreshCsrf().catch((e) => {
    csrfReady = null
    throw e
  })
  return csrfReady
}

/** Заголовки з актуальним XSRF-токеном (спершу гарантує CSRF-cookie) — для запитів поза `request`. */
export async function csrfHeaders(): Promise<Record<string, string>> {
  await ensureCsrf()
  return baseHeaders()
}

function baseHeaders(): Record<string, string> {
  const headers: Record<string, string> = { Accept: 'application/json' }
  const token = xsrfToken()
  if (token) headers['X-XSRF-TOKEN'] = token
  return headers
}

function parseJson(text: string): unknown {
  if (!text) return undefined
  try {
    return JSON.parse(text)
  } catch {
    return undefined
  }
}

function toError(status: number, body: unknown): ApiError {
  const b = body as { code?: unknown; message?: unknown; details?: unknown } | undefined
  if (b && typeof b.code === 'string' && typeof b.message === 'string') {
    const details =
      b.details && typeof b.details === 'object' && !Array.isArray(b.details) ? b.details : {}
    return new ApiError(status, b.code, b.message, details as Record<string, unknown>)
  }
  return new ApiError(status, 'http_error', MESSAGE_HTTP)
}

function notify(err: ApiError): void {
  if (err.status === 401) unauthorizedHandler?.()
  else if (err.status === 503 && err.code === 'knowledge_unavailable') unavailableHandler?.()
}

export async function request<T>(method: Method, path: string, body?: unknown): Promise<T> {
  const mutating = method !== 'GET'
  if (mutating) await ensureCsrf()

  for (let attempt = 0; ; attempt++) {
    const headers = baseHeaders()
    const init: RequestInit = { method, credentials: 'same-origin', headers }
    if (body !== undefined) {
      headers['Content-Type'] = 'application/json'
      init.body = JSON.stringify(body)
    }

    let res: Response
    try {
      res = await fetch(BASE + path, init)
    } catch {
      throw new ApiError(0, 'network_error', MESSAGE_NETWORK)
    }

    if (res.status === 419 && mutating && attempt === 0) {
      csrfReady = null
      await ensureCsrf()
      continue
    }
    if (res.status === 204) return undefined as T

    const parsed = parseJson(await res.text())
    if (!res.ok) {
      const err = toError(res.status, parsed)
      notify(err)
      throw err
    }
    return parsed as T
  }
}

/** GET бінарних даних (PDF): помилки — як у `request`, тіло — `ArrayBuffer`. */
export async function requestBytes(path: string): Promise<ArrayBuffer> {
  let res: Response
  try {
    res = await fetch(BASE + path, { credentials: 'same-origin', headers: baseHeaders() })
  } catch {
    throw new ApiError(0, 'network_error', MESSAGE_NETWORK)
  }
  if (!res.ok) {
    const err = toError(res.status, parseJson(await res.text()))
    notify(err)
    throw err
  }
  return res.arrayBuffer()
}

/** Завантаження multipart через XHR (fetch не дає прогресу відправки). */
export async function upload<T>(
  path: string,
  form: FormData,
  onProgress: (sent: number, total: number) => void,
): Promise<T> {
  await ensureCsrf()
  for (let attempt = 0; ; attempt++) {
    const res = await sendForm(path, form, onProgress)
    // Як у `request`: сесія/CSRF застаріли → нова cookie й один повтор тієї самої форми.
    if (res.status === 419 && attempt === 0) {
      csrfReady = null
      await ensureCsrf()
      continue
    }
    const parsed = parseJson(res.text)
    if (res.status >= 200 && res.status < 300) return parsed as T
    const err = toError(res.status, parsed)
    notify(err)
    throw err
  }
}

function sendForm(
  path: string,
  form: FormData,
  onProgress: (sent: number, total: number) => void,
): Promise<{ status: number; text: string }> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('POST', BASE + path)
    xhr.withCredentials = true
    for (const [name, value] of Object.entries(baseHeaders())) xhr.setRequestHeader(name, value)
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) onProgress(e.loaded, e.total)
    }
    xhr.onload = () => resolve({ status: xhr.status, text: xhr.responseText })
    xhr.onerror = () => reject(new ApiError(0, 'network_error', MESSAGE_NETWORK))
    xhr.send(form)
  })
}

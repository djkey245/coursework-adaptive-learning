import { beforeEach, describe, expect, it, vi } from 'vitest'

type Client = typeof import('./client')

function json(status: number, body: unknown): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  })
}

let fetchMock: ReturnType<typeof vi.fn>
let client: Client

beforeEach(async () => {
  vi.resetModules()
  document.cookie = 'XSRF-TOKEN=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/'
  fetchMock = vi.fn()
  vi.stubGlobal('fetch', fetchMock)
  client = await import('./client')
})

describe('request', () => {
  it('fetches csrf cookie once before first mutation', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url === '/sanctum/csrf-cookie' ? new Response(null, { status: 204 }) : json(200, {}),
    )
    await client.request('POST', '/auth/code', { email: 'a@b.c' })
    await client.request('POST', '/auth/code', { email: 'a@b.c' })
    await client.request('GET', '/me')
    const urls = fetchMock.mock.calls.map((c) => c[0])
    expect(urls.filter((u) => u === '/sanctum/csrf-cookie')).toHaveLength(1)
    expect(urls[0]).toBe('/sanctum/csrf-cookie')
    expect(urls[1]).toBe('/api/v1/auth/code')
  })

  it('does not fetch csrf cookie for GET', async () => {
    fetchMock.mockResolvedValue(json(200, { id: 1 }))
    await client.request('GET', '/me')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    expect(fetchMock.mock.calls[0][0]).toBe('/api/v1/me')
    expect(fetchMock.mock.calls[0][1].credentials).toBe('same-origin')
  })

  it('retries once on 419 after refreshing csrf', async () => {
    let mutations = 0
    fetchMock.mockImplementation(async (url: string) => {
      if (url === '/sanctum/csrf-cookie') return new Response(null, { status: 204 })
      mutations += 1
      return mutations === 1
        ? json(419, { code: 'csrf_mismatch', message: 'x' })
        : json(200, { ok: true })
    })
    const out = await client.request('POST', '/projects/1/known', { known: true })
    expect(out).toEqual({ ok: true })
    const urls = fetchMock.mock.calls.map((c) => c[0])
    expect(urls.filter((u) => u === '/sanctum/csrf-cookie')).toHaveLength(2)
    expect(mutations).toBe(2)
  })

  it('gives up after the second 419', async () => {
    fetchMock.mockImplementation(async (url: string) =>
      url === '/sanctum/csrf-cookie'
        ? new Response(null, { status: 204 })
        : json(419, { code: 'csrf_mismatch', message: 'Сесія застаріла', details: {} }),
    )
    await expect(client.request('POST', '/x')).rejects.toMatchObject({ status: 419 })
    expect(fetchMock.mock.calls.filter((c) => c[0] !== '/sanctum/csrf-cookie')).toHaveLength(2)
  })

  it('throws ApiError with code/message/details from body', async () => {
    fetchMock.mockResolvedValue(
      json(429, {
        code: 'too_many_requests',
        message: 'Забагато запитів',
        details: { retry_after: 12 },
      }),
    )
    const err = (await client.request('GET', '/me').catch((e) => e)) as InstanceType<
      Client['ApiError']
    >
    expect(err).toBeInstanceOf(client.ApiError)
    expect(err).toMatchObject({
      status: 429,
      code: 'too_many_requests',
      message: 'Забагато запитів',
      details: { retry_after: 12 },
    })
  })

  it('throws http_error with generic message for non-JSON body', async () => {
    fetchMock.mockResolvedValue(new Response('<html>Bad Gateway</html>', { status: 502 }))
    const err = (await client.request('GET', '/me').catch((e) => e)) as InstanceType<
      Client['ApiError']
    >
    expect(err).toBeInstanceOf(client.ApiError)
    expect(err.code).toBe('http_error')
    expect(err.status).toBe(502)
    expect(err.details).toEqual({})
    expect(err.message).toMatch(/[а-яіїє]/i)
  })

  it('calls onUnauthorized on 401 but not on 502 knowledge_auth_failed', async () => {
    const cb = vi.fn()
    client.onUnauthorized(cb)
    fetchMock.mockResolvedValueOnce(
      json(502, { code: 'knowledge_auth_failed', message: 'm', details: {} }),
    )
    await client.request('GET', '/projects').catch(() => {})
    expect(cb).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(json(401, { code: 'unauthorized', message: 'm', details: {} }))
    await client.request('GET', '/me').catch(() => {})
    expect(cb).toHaveBeenCalledTimes(1)
  })

  it('calls onServiceUnavailable on 503 knowledge_unavailable only', async () => {
    const cb = vi.fn()
    client.onServiceUnavailable(cb)
    fetchMock.mockResolvedValueOnce(json(503, { code: 'other', message: 'm', details: {} }))
    await client.request('GET', '/projects').catch(() => {})
    expect(cb).not.toHaveBeenCalled()
    fetchMock.mockResolvedValueOnce(
      json(503, { code: 'knowledge_unavailable', message: 'm', details: {} }),
    )
    await client.request('GET', '/projects').catch(() => {})
    expect(cb).toHaveBeenCalledTimes(1)
  })

  it('returns undefined on 204', async () => {
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
    expect(await client.request('GET', '/x')).toBeUndefined()
  })

  it('sends X-XSRF-TOKEN decoded from cookie', async () => {
    document.cookie = 'XSRF-TOKEN=ab%3D%3D%20c; path=/'
    fetchMock.mockResolvedValue(json(200, {}))
    await client.request('POST', '/x', { a: 1 })
    const init = fetchMock.mock.calls.at(-1)![1]
    expect(init.headers['X-XSRF-TOKEN']).toBe('ab== c')
    expect(init.headers.Accept).toBe('application/json')
    expect(init.headers['Content-Type']).toBe('application/json')
    expect(init.body).toBe('{"a":1}')
  })
})

class FakeXhr {
  static last: FakeXhr | undefined
  upload: {
    onprogress: ((e: { loaded: number; total: number; lengthComputable: boolean }) => void) | null
  } = {
    onprogress: null,
  }
  headers: Record<string, string> = {}
  status = 0
  responseText = ''
  onload: (() => void) | null = null
  onerror: (() => void) | null = null
  method = ''
  url = ''
  body: unknown
  withCredentials = false
  constructor() {
    FakeXhr.last = this
  }
  open(method: string, url: string) {
    this.method = method
    this.url = url
  }
  setRequestHeader(k: string, v: string) {
    this.headers[k] = v
  }
  send(body: unknown) {
    this.body = body
  }
}

describe('upload', () => {
  beforeEach(() => {
    FakeXhr.last = undefined
    vi.stubGlobal('XMLHttpRequest', FakeXhr)
    fetchMock.mockResolvedValue(new Response(null, { status: 204 }))
  })

  it('posts form with csrf header, reports progress and resolves JSON', async () => {
    document.cookie = 'XSRF-TOKEN=tok; path=/'
    const progress = vi.fn()
    const form = new FormData()
    const p = client.upload('/projects', form, progress)
    await vi.waitFor(() => expect(FakeXhr.last?.body).toBe(form))
    const x = FakeXhr.last!
    expect(x.method).toBe('POST')
    expect(x.url).toBe('/api/v1/projects')
    expect(x.headers['X-XSRF-TOKEN']).toBe('tok')
    expect(x.headers.Accept).toBe('application/json')
    expect(x.headers['Content-Type']).toBeUndefined()
    x.upload.onprogress!({ loaded: 5, total: 10, lengthComputable: true })
    expect(progress).toHaveBeenCalledWith(5, 10)
    x.status = 201
    x.responseText = '{"id":"p1"}'
    x.onload!()
    expect(await p).toEqual({ id: 'p1' })
  })

  it('rejects with ApiError and fires onUnauthorized on 401', async () => {
    const cb = vi.fn()
    client.onUnauthorized(cb)
    const p = client.upload('/projects', new FormData(), () => {})
    await vi.waitFor(() => expect(FakeXhr.last?.body).toBeDefined())
    FakeXhr.last!.status = 401
    FakeXhr.last!.responseText = '{"code":"unauthorized","message":"m","details":{}}'
    FakeXhr.last!.onload!()
    await expect(p).rejects.toMatchObject({ status: 401, code: 'unauthorized' })
    expect(cb).toHaveBeenCalledTimes(1)
  })

  it('на 419 оновлює CSRF-cookie й повторює відправку тієї самої форми один раз', async () => {
    const form = new FormData()
    const p = client.upload('/projects', form, () => {})
    await vi.waitFor(() => expect(FakeXhr.last?.body).toBe(form))
    const first = FakeXhr.last!
    first.status = 419
    first.responseText = '{"message":"CSRF token mismatch."}'
    first.onload!()
    await vi.waitFor(() => expect(FakeXhr.last).not.toBe(first))
    const second = FakeXhr.last!
    await vi.waitFor(() => expect(second.body).toBe(form))
    const csrfCalls = fetchMock.mock.calls.filter((c) => c[0] === '/sanctum/csrf-cookie')
    expect(csrfCalls).toHaveLength(2)
    second.status = 201
    second.responseText = '{"id":"p1"}'
    second.onload!()
    expect(await p).toEqual({ id: 'p1' })
  })

  it('повторний 419 після оновлення CSRF не зациклюється', async () => {
    const p = client.upload('/projects', new FormData(), () => {})
    await vi.waitFor(() => expect(FakeXhr.last?.body).toBeDefined())
    const first = FakeXhr.last!
    first.status = 419
    first.onload!()
    await vi.waitFor(() => expect(FakeXhr.last).not.toBe(first))
    const second = FakeXhr.last!
    await vi.waitFor(() => expect(second.body).toBeDefined())
    second.status = 419
    second.onload!()
    await expect(p).rejects.toMatchObject({ status: 419 })
  })

  it('rejects with network_error on transport failure', async () => {
    const p = client.upload('/projects', new FormData(), () => {})
    await vi.waitFor(() => expect(FakeXhr.last?.body).toBeDefined())
    FakeXhr.last!.onerror!()
    await expect(p).rejects.toMatchObject({ code: 'network_error' })
  })
})

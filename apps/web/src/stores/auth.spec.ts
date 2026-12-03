import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useAuth } from './auth'

const jsonResponse = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status })

/** Відповіді API за чергою; запит CSRF-cookie (кешується клієнтом на модуль) відповідає сам. */
const queue: Response[] = []
const fetchMock = vi.fn(async (url: string) =>
  url === '/sanctum/csrf-cookie' ? jsonResponse(204) : queue.shift()!,
)
const apiCalls = () => fetchMock.mock.calls.filter(([u]) => u !== '/sanctum/csrf-cookie')

beforeEach(() => {
  setActivePinia(createPinia())
  queue.length = 0
  fetchMock.mockClear()
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => vi.unstubAllGlobals())

const user = { id: 1, email: 'a@b.ua', name: 'A' }

describe('auth store', () => {
  it('init: GET /me заповнює користувача й ставить ready', async () => {
    queue.push(jsonResponse(200, user))
    const auth = useAuth()
    await auth.init()
    expect(auth.user).toEqual(user)
    expect(auth.ready).toBe(true)
  })

  it('init: 401 дає user=null, ready=true', async () => {
    queue.push(jsonResponse(401, { code: 'unauthorized', message: 'Потрібен вхід' }))
    const auth = useAuth()
    await auth.init()
    expect(auth.user).toBeNull()
    expect(auth.ready).toBe(true)
  })

  it('verify не надсилає device_name і зберігає користувача', async () => {
    queue.push(jsonResponse(200, { user }))
    const auth = useAuth()
    const res = await auth.verify('a@b.ua', '123456')

    expect(res).toEqual({ ok: true })
    expect(auth.user).toEqual(user)
    const [url, init] = apiCalls()[0] as unknown as [string, RequestInit]
    expect(url).toBe('/api/v1/auth/verify')
    expect(JSON.parse(init.body as string)).toEqual({ email: 'a@b.ua', code: '123456' })
  })

  it('verify: 422 device_name_required дає підказку про SANCTUM_STATEFUL_DOMAINS', async () => {
    queue.push(jsonResponse(422, { code: 'device_name_required', message: 'device_name required' }))
    const auth = useAuth()
    const res = await auth.verify('a@b.ua', '123456')

    expect(res.ok).toBe(false)
    expect(!res.ok && res.message).toBe(
      'Сесія не відкрилась: адреса застосунку не входить до SANCTUM_STATEFUL_DOMAINS. Перевірте налаштування сервера.',
    )
    expect(auth.user).toBeNull()
  })

  it('verify: invalid_code показує повідомлення API', async () => {
    queue.push(jsonResponse(422, { code: 'invalid_code', message: 'Невірний код' }))
    const res = await useAuth().verify('a@b.ua', '000000')
    expect(res).toEqual({ ok: false, message: 'Невірний код' })
  })

  it('requestCode: 429 повертає retryAfter', async () => {
    queue.push(
      jsonResponse(429, {
        code: 'too_many_requests',
        message: 'Забагато спроб',
        details: { retry_after: 42 },
      }),
    )
    const res = await useAuth().requestCode('a@b.ua')
    expect(res).toEqual({ ok: false, message: 'Забагато спроб', retryAfter: 42 })
  })

  it('requestCode: успіх', async () => {
    queue.push(jsonResponse(202, {}))
    expect(await useAuth().requestCode('a@b.ua')).toEqual({ ok: true })
  })

  it('logout скидає користувача', async () => {
    queue.push(jsonResponse(200, user))
    const auth = useAuth()
    await auth.init()
    queue.push(jsonResponse(204))
    await auth.logout()
    expect(auth.user).toBeNull()
  })
})

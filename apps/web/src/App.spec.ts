import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { createMemoryHistory } from 'vue-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from './App.vue'
import { ApiError, request } from './api/client'
import { safeNext } from './lib/safeNext'
import { createAppRouter } from './router'
import { useAuth } from './stores/auth'

const json = (status: number, body?: unknown) =>
  new Response(body === undefined ? null : JSON.stringify(body), { status })

const me = { id: 1, email: 'a@b.ua', name: 'A' }

async function setup(path: string, meResponse: Response) {
  const pinia = createPinia()
  setActivePinia(pinia)
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => (url === '/api/v1/me' ? meResponse : json(204))),
  )
  const router = createAppRouter(createMemoryHistory())
  router.push(path)
  await router.isReady()
  const wrapper = mount(App, { global: { plugins: [pinia, router] } })
  await flushPromises()
  return { router, wrapper }
}

afterEach(() => vi.unstubAllGlobals())

describe('guard', () => {
  it('гість на / потрапляє на /login?next=/', async () => {
    const { router, wrapper } = await setup('/', json(401, { code: 'unauthorized', message: 'x' }))
    expect(router.currentRoute.value.fullPath).toBe('/login?next=/')
    expect(wrapper.find('[data-test=login]').exists()).toBe(true)
  })

  it('гість на /projects/7/map зберігає next', async () => {
    const { router } = await setup(
      '/projects/7/map',
      json(401, { code: 'unauthorized', message: 'x' }),
    )
    expect(router.currentRoute.value.query.next).toBe('/projects/7/map')
  })

  it('користувач із сесією бачить бібліотеку, а /login веде за next', async () => {
    const { router, wrapper } = await setup('/', json(200, me))
    expect(wrapper.find('[data-test=library]').exists()).toBe(true)
    await router.push('/login?next=/projects/7')
    expect(router.currentRoute.value.path).toBe('/projects/7/path')
  })

  it('невідомий шлях редіректить на /', async () => {
    const { router } = await setup('/nope/zzz', json(200, me))
    expect(router.currentRoute.value.path).toBe('/')
  })
})

describe('safeNext', () => {
  it.each([
    ['/projects/1', '/projects/1'],
    ['//evil.com', '/'],
    ['https://evil.com', '/'],
    [undefined, '/'],
    [['/a'], '/'],
  ])('%s → %s', (input, expected) => {
    expect(safeNext(input)).toBe(expected)
  })
})

describe('глобальні обробники', () => {
  const reload = vi.fn()
  beforeEach(() => vi.stubGlobal('location', { reload }))

  it('401 під час роботи скидає користувача й веде на вхід із next', async () => {
    const { router } = await setup('/projects/3/path', json(200, me))
    expect(useAuth().user).toEqual(me)
    ;(fetch as ReturnType<typeof vi.fn>).mockImplementation(async () =>
      json(401, { code: 'unauthorized', message: 'Потрібен вхід' }),
    )
    await expect(request('GET', '/projects')).rejects.toBeInstanceOf(ApiError)
    await flushPromises()

    expect(useAuth().user).toBeNull()
    expect(router.currentRoute.value.name).toBe('login')
    expect(router.currentRoute.value.query.next).toBe('/projects/3/path')
  })

  it('503 knowledge_unavailable показує банер, «Повторити» перезавантажує', async () => {
    const { wrapper } = await setup('/', json(200, me))
    ;(fetch as ReturnType<typeof vi.fn>).mockImplementation(async () =>
      json(503, { code: 'knowledge_unavailable', message: 'Сервіс знань недоступний' }),
    )
    await expect(request('GET', '/projects')).rejects.toBeInstanceOf(ApiError)
    await flushPromises()

    const banner = wrapper.find('[data-test=unavailable]')
    expect(banner.text()).toContain('Сервіс знань недоступний')
    await banner.find('button').trigger('click')
    expect(reload).toHaveBeenCalled()
  })
})

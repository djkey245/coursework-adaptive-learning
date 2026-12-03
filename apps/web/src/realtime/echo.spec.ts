import { beforeEach, describe, expect, it, vi } from 'vitest'

const bound: Record<string, (s: { previous: string; current: string }) => void> = {}
const channel = { listen: vi.fn(), stopListening: vi.fn() }
let options: Record<string, unknown> = {}
const ctor = vi.fn((o: Record<string, unknown>) => (options = o))
const leave = vi.fn()

vi.mock('laravel-echo', () => ({
  default: class {
    connector = {
      pusher: {
        connection: {
          bind: (ev: string, fn: never) => (bound[ev] = fn),
          unbind: vi.fn(),
        },
      },
    }
    constructor(opts: Record<string, unknown>) {
      ctor(opts)
    }
    private() {
      return channel
    }
    leave = leave
  },
}))
vi.mock('pusher-js', () => ({ default: class {} }))
vi.mock('@/api/client', () => ({
  csrfHeaders: vi.fn(async () => ({ Accept: 'application/json', 'X-XSRF-TOKEN': 'tok' })),
}))

import { onReconnect, subscribeProject } from './echo'

describe('echo', () => {
  beforeEach(() => vi.clearAllMocks())

  it('subscribes to the private project channel and leaves on unsubscribe', () => {
    const cb = vi.fn()
    const off = subscribeProject('p1', cb)
    expect(channel.listen).toHaveBeenCalledWith('.progress', cb)
    off()
    expect(leave).toHaveBeenCalledWith('projects.p1')
  })

  it('кілька підписників: leave лише після відписки останнього', () => {
    const a = vi.fn()
    const b = vi.fn()
    const offA = subscribeProject('shared', a)
    const offB = subscribeProject('shared', b)
    offA()
    expect(channel.stopListening).toHaveBeenCalledWith('.progress', a)
    expect(leave).not.toHaveBeenCalled()
    offA()
    expect(leave).not.toHaveBeenCalled()
    offB()
    expect(channel.stopListening).toHaveBeenCalledWith('.progress', b)
    expect(leave).toHaveBeenCalledTimes(1)
    expect(leave).toHaveBeenCalledWith('projects.shared')
  })

  it('authorizes channels via fetch with the CSRF header', async () => {
    const fetchMock = vi.fn(async () => new Response(JSON.stringify({ auth: 'k:sig' })))
    vi.stubGlobal('fetch', fetchMock)
    subscribeProject('x', () => {})
    const opts = options as {
      authorizer: (c: { name: string }) => {
        authorize: (id: string, cb: (e: unknown, d: unknown) => void) => void
      }
    }
    const result = await new Promise((resolve) =>
      opts
        .authorizer({ name: 'private-projects.p1' })
        .authorize('123.456', (e: unknown, d: unknown) => resolve({ e, d })),
    )
    expect(result).toEqual({ e: null, d: { auth: 'k:sig' } })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('/broadcasting/auth')
    expect((init.headers as Record<string, string>)['X-XSRF-TOKEN']).toBe('tok')
    expect(JSON.parse(init.body as string)).toEqual({
      socket_id: '123.456',
      channel_name: 'private-projects.p1',
    })
  })

  it('fires onReconnect only after a disconnect, not on the first connect', () => {
    const cb = vi.fn()
    onReconnect(cb)
    const change = bound.state_change
    change({ previous: 'connecting', current: 'connected' })
    expect(cb).not.toHaveBeenCalled()
    change({ previous: 'connected', current: 'unavailable' })
    change({ previous: 'unavailable', current: 'connected' })
    expect(cb).toHaveBeenCalledTimes(1)
  })

  it('fires onReconnect after a transient connected -> connecting -> connected drop', () => {
    const cb = vi.fn()
    onReconnect(cb)
    const change = bound.state_change
    change({ previous: 'connecting', current: 'connected' })
    change({ previous: 'connected', current: 'connecting' })
    expect(cb).not.toHaveBeenCalled()
    change({ previous: 'connecting', current: 'connected' })
    expect(cb).toHaveBeenCalledTimes(1)
  })
})

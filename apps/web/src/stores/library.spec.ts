import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/endpoints'
import type { Project, RunProgress } from '@/api/types'

const handlers = new Map<string, (p: RunProgress) => void>()
const offs = new Map<string, ReturnType<typeof vi.fn>>()
const subscribeProject = vi.fn((id: string, cb: (p: RunProgress) => void) => {
  handlers.set(id, cb)
  const off = vi.fn()
  offs.set(id, off)
  return off
})
vi.mock('@/realtime/echo', () => ({
  subscribeProject: (...a: [string, never]) => subscribeProject(...a),
}))

import { useLibrary } from './library'

function project(id: string, status = 'running'): Project {
  return {
    id,
    title: id,
    created_at: null,
    updated_at: null,
    plan: { goal: null, has_roadmap: false },
    book: {
      run_id: 'r',
      profile: 'default',
      p_humanities: null,
      estimate: null,
      status,
      progress: {},
    },
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  subscribeProject.mockClear()
  handlers.clear()
  offs.clear()
})

describe('useLibrary', () => {
  it('load() двічі підписує кожен незавершений проєкт один раз', async () => {
    vi.spyOn(api.projects, 'list').mockResolvedValue([project('a'), project('b', 'done')])
    const lib = useLibrary()
    await lib.load()
    await lib.load()
    expect(subscribeProject).toHaveBeenCalledTimes(1)
    expect(subscribeProject).toHaveBeenCalledWith('a', expect.any(Function))
  })

  it('подія done відписує канал', async () => {
    vi.spyOn(api.projects, 'list').mockResolvedValue([project('a')])
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('a', 'done'))
    const lib = useLibrary()
    await lib.load()
    handlers.get('a')!({ run_id: 'r', seq: 1, at: '', status: 'done' })
    expect(offs.get('a')).toHaveBeenCalledTimes(1)
  })

  it('load() відписує завершені й зниклі проєкти', async () => {
    const list = vi.spyOn(api.projects, 'list')
    list.mockResolvedValueOnce([project('a'), project('b')])
    const lib = useLibrary()
    await lib.load()
    list.mockResolvedValueOnce([project('a', 'failed')])
    await lib.load()
    expect(offs.get('a')).toHaveBeenCalledTimes(1)
    expect(offs.get('b')).toHaveBeenCalledTimes(1)
  })

  it('unwatchAll відписує все', async () => {
    vi.spyOn(api.projects, 'list').mockResolvedValue([project('a'), project('b')])
    const lib = useLibrary()
    await lib.load()
    lib.unwatchAll()
    expect(offs.get('a')).toHaveBeenCalledTimes(1)
    expect(offs.get('b')).toHaveBeenCalledTimes(1)
  })

  it('пізній load() після unwatchAll не підписується', async () => {
    let resolve!: (v: Project[]) => void
    vi.spyOn(api.projects, 'list').mockReturnValue(new Promise((r) => (resolve = r)))
    const lib = useLibrary()
    const pending = lib.load()
    lib.unwatchAll()
    resolve([project('a')])
    await pending
    expect(subscribeProject).not.toHaveBeenCalled()
  })
})

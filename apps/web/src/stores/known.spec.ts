import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Overrides, Plan } from '@/api/types'
import { useKnown } from './known'
import { useProject } from './project'
import { useToast } from './toast'

function plan(known: string[]): Plan {
  return {
    goal: 'g',
    purpose: null,
    hours_per_week: 5,
    deadline: null,
    targets: [],
    needs_clarification: false,
    self_level: null,
    known_sections: [],
    overrides: { known },
    quiz: null,
  }
}

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

let project: ReturnType<typeof useProject>
let loadRoadmap: ReturnType<typeof vi.fn>

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  project = useProject()
  project.projectId = 'p1'
  project.plan = plan(['a'])
  loadRoadmap = vi.fn().mockResolvedValue(null)
  project.loadRoadmap = loadRoadmap as never
})

describe('useKnown', () => {
  it('known береться з plan.overrides.known', () => {
    expect([...useKnown().set]).toEqual(['a'])
  })

  it('оптимістично оновлює стан; два mark виконуються послідовно й дають один loadRoadmap', async () => {
    const d1 = deferred<{ overrides: Overrides }>()
    const d2 = deferred<{ overrides: Overrides }>()
    const spy = vi
      .spyOn(api.plan, 'known')
      .mockImplementationOnce(() => d1.promise)
      .mockImplementationOnce(() => d2.promise)
    const known = useKnown()
    const m1 = known.mark(['b'], true)
    const m2 = known.mark(['c'], true)
    expect(known.set.has('b')).toBe(true)
    expect(known.set.has('c')).toBe(true)
    await Promise.resolve()
    expect(spy).toHaveBeenCalledTimes(1)
    d1.resolve({ overrides: { known: ['a', 'b'] } })
    await vi.waitFor(() => expect(spy).toHaveBeenCalledTimes(2))
    expect(loadRoadmap).not.toHaveBeenCalled()
    d2.resolve({ overrides: { known: ['a', 'b', 'c'] } })
    await Promise.all([m1, m2])
    expect(spy.mock.calls).toEqual([
      ['p1', ['b'], true],
      ['p1', ['c'], true],
    ])
    expect(loadRoadmap).toHaveBeenCalledOnce()
    expect(project.plan?.overrides.known).toEqual(['a', 'b', 'c'])
    expect([...known.set].sort()).toEqual(['a', 'b', 'c'])
  })

  it('помилка відкатує стан і показує тост', async () => {
    vi.spyOn(api.plan, 'known').mockRejectedValue(new ApiError(500, 'x', 'Збій'))
    const known = useKnown()
    await known.mark(['b'], true)
    expect(known.set.has('b')).toBe(false)
    expect([...known.set]).toEqual(['a'])
    expect(useToast().current?.text).toBe('Не вдалося зберегти відмітку')
  })

  it('markWithUndo: тост і «Скасувати» повертає лише змінені теми', async () => {
    vi.spyOn(api.plan, 'known').mockImplementation(async (_id, ids, value) => ({
      overrides: {
        known: value
          ? [...new Set([...(project.plan?.overrides.known ?? []), ...ids])]
          : (project.plan?.overrides.known ?? []).filter((x) => !ids.includes(x)),
      },
    }))
    const known = useKnown()
    await known.markWithUndo(['a', 'b'], true)
    const toast = useToast()
    expect(toast.current?.text).toBe('Позначено як знайоме')
    expect(toast.current?.action?.label).toBe('Скасувати')
    toast.current?.action?.run()
    await vi.waitFor(() => expect([...known.set]).toEqual(['a']))
    await known.markWithUndo(['a'], false)
    expect(useToast().current?.text).toBe('Відмітку знято')
  })

  it('«Скасувати» після перемикання проєкту нічого не робить з іншим проєктом', async () => {
    const spy = vi.spyOn(api.plan, 'known').mockResolvedValue({ overrides: { known: ['a', 'b'] } })
    const known = useKnown()
    await known.markWithUndo(['b'], true)
    expect(spy).toHaveBeenCalledWith('p1', ['b'], true)
    const undo = useToast().current?.action
    project.projectId = 'p2'
    project.plan = plan(['x'])
    spy.mockClear()
    undo?.run()
    await Promise.resolve()
    await Promise.resolve()
    expect(spy).not.toHaveBeenCalled()
    expect([...known.set]).toEqual(['x'])
  })

  it('markWithUndo без змін: ні запиту, ні тосту', async () => {
    const spy = vi.spyOn(api.plan, 'known')
    await useKnown().markWithUndo(['a'], true)
    expect(spy).not.toHaveBeenCalled()
    expect(useToast().current).toBeNull()
  })
})

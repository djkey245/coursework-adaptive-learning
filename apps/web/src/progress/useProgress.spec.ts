import { beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, ref } from 'vue'
import type { RunProgress } from '@/api/types'

const handlers: Record<string, (p: RunProgress) => void> = {}
const unsubs: Record<string, ReturnType<typeof vi.fn>> = {}
let reconnectCb: () => void = () => {}

vi.mock('@/realtime/echo', () => ({
  onReconnect: vi.fn((cb: () => void) => {
    reconnectCb = cb
    return () => {}
  }),
  subscribeProject: vi.fn((id: string, cb: (p: RunProgress) => void) => {
    handlers[id] = cb
    return (unsubs[id] = vi.fn())
  }),
}))

import { subscribeProject } from '@/realtime/echo'
import { useProgress } from './useProgress'

const prog = (seq: number, over: Partial<RunProgress> = {}): RunProgress => ({
  run_id: 'r',
  seq,
  at: '2026-11-30T10:00:00Z',
  status: 'running',
  ...over,
})

describe('useProgress', () => {
  beforeEach(() => vi.clearAllMocks())

  it('ignores stale and duplicate seq events', () => {
    const scope = effectScope()
    const { progress } = scope.run(() => useProgress(ref('p1'), ref(null), async () => null))!
    handlers.p1(prog(5, { steps_done: 3 }))
    handlers.p1(prog(4, { steps_done: 1 }))
    handlers.p1(prog(5, { steps_done: 9 }))
    expect(progress.value?.steps_done).toBe(3)
    handlers.p1(prog(6, { steps_done: 4 }))
    expect(progress.value?.steps_done).toBe(4)
    scope.stop()
  })

  it('refetches on reconnect and applies the result', async () => {
    const refetch = vi.fn(async () => prog(7, { steps_done: 6 }))
    const scope = effectScope()
    const { progress } = scope.run(() => useProgress(ref('p1'), ref(null), refetch))!
    reconnectCb()
    await vi.waitFor(() => expect(progress.value?.seq).toBe(7))
    expect(refetch).toHaveBeenCalledTimes(1)
    scope.stop()
  })

  it('resubscribes when projectId changes and cleans up on stop', async () => {
    const id = ref<string | null>('p1')
    const scope = effectScope()
    scope.run(() => useProgress(id, ref(null), async () => null))
    expect(subscribeProject).toHaveBeenCalledWith('p1', expect.any(Function))
    id.value = 'p2'
    await nextTick()
    expect(unsubs.p1).toHaveBeenCalledTimes(1)
    expect(subscribeProject).toHaveBeenCalledWith('p2', expect.any(Function))
    scope.stop()
    expect(unsubs.p2).toHaveBeenCalledTimes(1)
  })
})

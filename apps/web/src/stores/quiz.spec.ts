import { flushPromises } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Plan, Project, QuizView } from '@/api/types'

const quizHandlers = new Map<string, (q: QuizView) => void>()
const reconnectCbs: (() => void)[] = []
const reconnectCb = () => reconnectCbs.forEach((f) => f())
vi.mock('@/realtime/echo', () => ({
  onReconnect: vi.fn((cb: () => void) => {
    reconnectCbs.push(cb)
    return () => {}
  }),
  subscribeProject: vi.fn(() => () => {}),
  subscribeQuiz: vi.fn((id: string, cb: (q: QuizView) => void) => {
    quizHandlers.set(id, cb)
    return () => quizHandlers.delete(id)
  }),
}))

import { useProject } from './project'

function project(id = 'p1'): Project {
  return {
    id,
    title: 'Книга',
    created_at: null,
    updated_at: null,
    plan: { goal: 'g', has_roadmap: false },
    book: {
      run_id: 'r',
      profile: 'default',
      p_humanities: null,
      estimate: null,
      status: 'running',
      progress: {},
    },
  }
}

const item = (id: string) => ({
  id,
  section: 'Розділ',
  stem: `Питання ${id}`,
  options: ['a', 'b', 'c', 'd'],
})

function quiz(over: Partial<QuizView> = {}): QuizView {
  return {
    status: 'ready',
    budget: 6,
    required: null,
    extended: 0,
    finished: false,
    answered: [],
    current: item('q1'),
    remaining_in_budget: 6,
    ...over,
  }
}

function plan(q: QuizView | null): Plan {
  return {
    goal: 'g',
    purpose: null,
    hours_per_week: 5,
    deadline: null,
    targets: [],
    needs_clarification: false,
    self_level: null,
    known_sections: [],
    overrides: {},
    quiz: q,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  localStorage.clear()
  quizHandlers.clear()
  reconnectCbs.length = 0
})
afterEach(() => useProject().close())

describe('стор: тест рівня', () => {
  it('подія .quiz оновлює current', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan(quiz({ status: 'generating', current: null })))
    const s = useProject()
    await s.open('p1')
    expect(s.quiz?.current).toBeNull()
    quizHandlers.get('p1')?.(quiz({ current: item('q2') }))
    expect(s.quiz?.current?.id).toBe('q2')
    expect(s.plan?.quiz?.current?.id).toBe('q2')
  })

  it('наздоганяє після reconnect і повернення вкладки', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan(quiz({ current: null, status: 'generating' })))
    const get = vi.spyOn(api.quiz, 'get').mockResolvedValue(quiz({ current: item('q9') }))
    const s = useProject()
    await s.open('p1')
    reconnectCb()
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(1)
    expect(s.quiz?.current?.id).toBe('q9')
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('quizAnswer надсилає id поточного питання й оновлює стан з відповіді', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan(quiz()))
    const next = quiz({ current: item('q2'), remaining_in_budget: 5 })
    const answer = vi
      .spyOn(api.quiz, 'answer')
      .mockResolvedValue({ correct: true, quote: 'Цитата', quiz: next })
    const s = useProject()
    await s.open('p1')
    expect(await s.quizAnswer(2)).toEqual({ correct: true, quote: 'Цитата' })
    expect(answer).toHaveBeenCalledWith('p1', 'q1', 2)
    expect(s.quiz?.current?.id).toBe('q2')
  })

  it('відповідь для іншого проєкту після await ігнорується', async () => {
    vi.spyOn(api.projects, 'get').mockImplementation(async (id) => project(id))
    vi.spyOn(api.plan, 'get').mockImplementation(async (id) =>
      plan(id === 'p1' ? quiz() : quiz({ current: item('b1') })),
    )
    let resolve!: (v: { correct: boolean; quote: string; quiz: QuizView }) => void
    vi.spyOn(api.quiz, 'answer').mockImplementation(() => new Promise((res) => (resolve = res)))
    const s = useProject()
    await s.open('p1')
    const pending = s.quizAnswer(0)
    await s.open('p2')
    resolve({ correct: true, quote: '', quiz: quiz({ current: item('a2') }) })
    await pending
    expect(s.projectId).toBe('p2')
    expect(s.quiz?.current?.id).toBe('b1')
  })

  it('подія старого проєкту після переходу не міняє стан', async () => {
    vi.spyOn(api.projects, 'get').mockImplementation(async (id) => project(id))
    vi.spyOn(api.plan, 'get').mockImplementation(async (id) =>
      plan(id === 'p1' ? quiz() : quiz({ current: item('b1') })),
    )
    const s = useProject()
    await s.open('p1')
    const stale = quizHandlers.get('p1')!
    await s.open('p2')
    stale(quiz({ current: item('zzz') }))
    expect(s.quiz?.current?.id).toBe('b1')
  })

  it('no_question перечитує тест і прокидає помилку', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan(quiz()))
    vi.spyOn(api.quiz, 'answer').mockRejectedValue(
      new ApiError(409, 'no_question', 'Це питання вже не поточне'),
    )
    const get = vi.spyOn(api.quiz, 'get').mockResolvedValue(quiz({ current: item('q2') }))
    const s = useProject()
    await s.open('p1')
    await expect(s.quizAnswer(1)).rejects.toThrow('Це питання вже не поточне')
    expect(get).toHaveBeenCalled()
    expect(s.quiz?.current?.id).toBe('q2')
  })

  it('quizMore і quizFinish застосовують відповідь', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project())
    vi.spyOn(api.plan, 'get').mockResolvedValue(
      plan(quiz({ current: null, remaining_in_budget: 0 })),
    )
    vi.spyOn(api.quiz, 'more').mockResolvedValue(
      quiz({ status: 'generating', current: null, extended: 4, remaining_in_budget: 4 }),
    )
    vi.spyOn(api.quiz, 'finish').mockResolvedValue(quiz({ finished: true, current: null }))
    const s = useProject()
    await s.open('p1')
    await s.quizMore()
    expect(s.quiz?.status).toBe('generating')
    await s.quizFinish()
    expect(s.quiz?.finished).toBe(true)
  })
})

import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { flushPromises } from '@vue/test-utils'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Plan, Project, QuizView, Roadmap, RunProgress } from '@/api/types'
import { getBefore, getGoalDraft, setGoalDraft } from '@/lib/drafts'

const handlers = new Map<string, (p: RunProgress) => void>()
const reconnectCbs: (() => void)[] = []
const reconnectCb = () => reconnectCbs.forEach((f) => f())
vi.mock('@/realtime/echo', () => ({
  onReconnect: vi.fn((cb: () => void) => {
    reconnectCbs.push(cb)
    return () => {}
  }),
  subscribeQuiz: vi.fn(() => () => {}),
  subscribeProject: vi.fn((id: string, cb: (p: RunProgress) => void) => {
    handlers.set(id, cb)
    return () => handlers.delete(id)
  }),
}))

import { projectScreen, useProject } from './project'
import { useToast } from './toast'

function project(status = 'done', over: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    title: 'Книга',
    created_at: null,
    updated_at: null,
    plan: { goal: null, has_roadmap: false },
    book: {
      run_id: 'r1',
      profile: 'default',
      p_humanities: null,
      estimate: null,
      status,
      progress: {},
    },
    ...over,
  }
}

function failedProject(): Project {
  const p = project('failed')
  p.book.progress = {
    run_id: 'r1',
    seq: 3,
    at: '',
    status: 'failed',
    error: { code: 'x', message: 'Збій моделі', retryable: true },
  }
  return p
}

function plan(over: Partial<Plan> = {}): Plan {
  return {
    goal: null,
    purpose: null,
    hours_per_week: 5,
    deadline: null,
    targets: [],
    needs_clarification: false,
    self_level: null,
    known_sections: [],
    overrides: {},
    quiz: null,
    ...over,
  }
}

function roadmap(total: number): Roadmap {
  return { run_id: 'r1', goal: 'g', targets: [], stages: [], total_minutes: total }
}

function quizView(over: Partial<QuizView> = {}): QuizView {
  return {
    status: 'ready',
    budget: 6,
    required: null,
    extended: 0,
    finished: false,
    answered: [],
    current: { id: 'q1', section: 'Розділ', stem: 'Питання?', options: ['a', 'b', 'c', 'd'] },
    remaining_in_budget: 6,
    ...over,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  localStorage.clear()
  handlers.clear()
  reconnectCbs.length = 0
})

afterEach(() => useProject().close())

describe('projectScreen', () => {
  const base = { status: 'done', hasGoal: true, quizActive: false, readyPending: false }
  it.each(['pending', 'running', 'waiting'])('%s → processing', (status) => {
    expect(projectScreen({ ...base, status })).toBe('processing')
  })
  it('failed без активного тесту → failed', () =>
    expect(projectScreen({ ...base, status: 'failed' })).toBe('failed'))
  it('failed з активним тестом → processing (учень дограє питання)', () =>
    expect(projectScreen({ ...base, status: 'failed', quizActive: true })).toBe('processing'))
  it('тест під час обробки лишає processing', () =>
    expect(projectScreen({ ...base, status: 'running', quizActive: true })).toBe('processing'))
  it('done без цілі → goal', () => expect(projectScreen({ ...base, hasGoal: false })).toBe('goal'))
  it('done з активним тестом → quiz', () =>
    expect(projectScreen({ ...base, quizActive: true, readyPending: true })).toBe('quiz'))
  it('після тесту показується ready, потім tabs', () => {
    expect(projectScreen({ ...base, readyPending: true })).toBe('ready')
    expect(projectScreen(base)).toBe('tabs')
  })
  it('невідомий статус → processing', () =>
    expect(projectScreen({ ...base, status: null })).toBe('processing'))
})

describe('useProject', () => {
  function mockDone(p: Plan = plan()) {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(p)
  }

  it('submitGoal лише зберігає ціль: роадмап не будується, поки тест не завершено', async () => {
    mockDone()
    const put = vi
      .spyOn(api.plan, 'put')
      .mockResolvedValue(
        plan({ goal: 'g', quiz: quizView({ status: 'generating', current: null }) }),
      )
    const rm = vi.spyOn(api.plan, 'roadmap').mockResolvedValue(roadmap(100))
    setGoalDraft('p1', 'g')
    const s = useProject()
    await s.open('p1')
    expect(await s.submitGoal('g')).toBe(true)
    expect(put).toHaveBeenCalledWith('p1', { goal: 'g' })
    expect(rm).not.toHaveBeenCalled()
    expect(getGoalDraft('p1')).toBeNull()
    expect(s.quiz?.status).toBe('generating')
    expect(s.hasGoal).toBe(true)
    expect(s.screen).toBe('quiz')
    expect(getBefore('p1')).toBeNull()
  })

  it('submitGoal: помилка Laravel лишає чернетку й повертає false', async () => {
    mockDone()
    setGoalDraft('p1', 'Мета')
    vi.spyOn(api.plan, 'put').mockRejectedValue(new ApiError(0, 'network_error', 'Немає зв’язку'))
    const s = useProject()
    await s.open('p1')
    expect(await s.submitGoal('Мета')).toBe(false)
    expect(getGoalDraft('p1')).toBe('Мета')
    expect(s.goalError).toBe('Немає зв’язку')
  })

  it('submitGoal з needs_clarification не рахується успіхом', async () => {
    mockDone()
    vi.spyOn(api.plan, 'put').mockResolvedValue(plan({ goal: 'g', needs_clarification: true }))
    const s = useProject()
    await s.open('p1')
    expect(await s.submitGoal('g')).toBe(false)
    expect(s.hasGoal).toBe(false)
  })

  it('під час обробки ціль працює: екран лишається processing', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan())
    vi.spyOn(api.plan, 'put').mockResolvedValue(plan({ goal: 'g', quiz: quizView() }))
    const s = useProject()
    await s.open('p1')
    expect(s.onboardingStep).toBe('goal')
    await s.submitGoal('g')
    expect(s.screen).toBe('processing')
    expect(s.quiz?.current?.id).toBe('q1')
  })

  it('open refetches project on reconnect', async () => {
    mockDone()
    const get = vi.mocked(api.projects.get)
    const s = useProject()
    await s.open('p1')
    expect(get).toHaveBeenCalledTimes(1)
    reconnectCb()
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(2)
  })

  it('open refetches project when the tab becomes visible', async () => {
    mockDone()
    const get = vi.mocked(api.projects.get)
    const s = useProject()
    await s.open('p1')
    document.dispatchEvent(new Event('visibilitychange'))
    await flushPromises()
    expect(get).toHaveBeenCalledTimes(2)
    s.close()
  })

  it('plan_required/goal_unclear from roadmap switch view state to goal form', async () => {
    mockDone(plan({ goal: 'g' }))
    vi.spyOn(api.plan, 'roadmap').mockRejectedValue(
      new ApiError(409, 'goal_unclear', 'Ціль потрібно уточнити'),
    )
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('tabs')
    await s.loadRoadmap()
    expect(s.hasGoal).toBe(false)
    expect(s.screen).toBe('goal')
  })

  it('quiz_active від роадмапу не помилка: перечитує тест і повертає null', async () => {
    mockDone(plan({ goal: 'g', quiz: quizView({ finished: true }) }))
    vi.spyOn(api.plan, 'roadmap').mockRejectedValue(
      new ApiError(409, 'quiz_active', 'Тест ще триває'),
    )
    const get = vi.spyOn(api.quiz, 'get').mockResolvedValue(quizView())
    const s = useProject()
    await s.open('p1')
    expect(await s.loadRoadmap()).toBeNull()
    expect(get).toHaveBeenCalledWith('p1')
    expect(s.screen).toBe('quiz')
  })

  it('інші помилки роадмапу прокидаються', async () => {
    mockDone(plan({ goal: 'g' }))
    vi.spyOn(api.plan, 'roadmap').mockRejectedValue(new ApiError(500, 'http_error', 'збій'))
    const s = useProject()
    await s.open('p1')
    await expect(s.loadRoadmap()).rejects.toThrow('збій')
  })

  it('відкриття проєкту з ціллю без тесту → вкладки', async () => {
    mockDone(plan({ goal: 'g' }))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('tabs')
  })

  it('відкриття з активним тестом → quiz і крок питань', async () => {
    mockDone(plan({ goal: 'g', quiz: quizView() }))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('quiz')
    expect(s.onboardingStep).toBe('quiz')
  })

  it('перезавантаження з ціллю, але без запущеного тесту, веде на крок «темп»', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(
      plan({ goal: 'g', quiz: quizView({ status: 'idle', current: null }) }),
    )
    const s = useProject()
    await s.open('p1')
    expect(s.onboardingStep).toBe('pace')
  })

  it('idle-тест із ціллю активний (як у RoadmapController) і запускає GET /quiz', async () => {
    mockDone(plan({ goal: 'g', quiz: quizView({ status: 'idle', current: null }) }))
    const get = vi
      .spyOn(api.quiz, 'get')
      .mockResolvedValue(quizView({ status: 'generating', current: null }))
    const s = useProject()
    await s.open('p1')
    await flushPromises()
    expect(get).toHaveBeenCalledWith('p1')
    expect(s.quizActive).toBe(true)
    expect(s.screen).toBe('quiz')
    expect(s.quiz?.status).toBe('generating')
  })

  it('завершений тест → вкладки; недоступний → теж', async () => {
    mockDone(plan({ goal: 'g', quiz: quizView({ finished: true }) }))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('tabs')
    mockDone(plan({ goal: 'g', quiz: quizView({ status: 'unavailable', current: null }) }))
    await s.open('p1')
    expect(s.screen).toBe('tabs')
  })

  it('savePrefs надсилає лише темп, ціль і чернетку не чіпає', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan())
    const put = vi.spyOn(api.plan, 'put').mockResolvedValue(plan({ purpose: 'exam' }))
    const s = useProject()
    await s.open('p1')
    await s.savePrefs({ purpose: 'exam', hours_per_week: 10, deadline: null })
    expect(put).toHaveBeenCalledWith('p1', { purpose: 'exam', hours_per_week: 10, deadline: null })
    expect(s.plan?.purpose).toBe('exam')
  })

  it('done наживо під час тесту: екран переходить на quiz, чернетка сама не йде', async () => {
    vi.spyOn(api.projects, 'get')
      .mockResolvedValueOnce(project('running'))
      .mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan({ goal: 'g', quiz: quizView() }))
    setGoalDraft('p1', 'Мета')
    const put = vi.spyOn(api.plan, 'put')
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('processing')
    handlers.get('p1')?.({ run_id: 'r1', seq: 5, at: '2026-11-30T10:00:00Z', status: 'done' })
    await flushPromises()
    expect(s.screen).toBe('quiz')
    expect(put).not.toHaveBeenCalled()
  })

  it('done наживо після завершеного тесту: ready, потім tabs', async () => {
    vi.spyOn(api.projects, 'get')
      .mockResolvedValueOnce(project('running'))
      .mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(
      plan({ goal: 'g', quiz: quizView({ finished: true }) }),
    )
    const s = useProject()
    await s.open('p1')
    handlers.get('p1')?.({ run_id: 'r1', seq: 5, at: '', status: 'done' })
    await flushPromises()
    expect(s.screen).toBe('ready')
    s.dismissReady()
    expect(s.screen).toBe('tabs')
  })

  it('збій GET /plan після done не вішає екран: settleError і повтор', async () => {
    vi.spyOn(api.projects, 'get')
      .mockResolvedValueOnce(project('running'))
      .mockResolvedValue(project('done'))
    const get = vi
      .spyOn(api.plan, 'get')
      .mockRejectedValueOnce(new ApiError(503, 'http_error', 'Сервіс недоступний'))
      .mockRejectedValueOnce(new ApiError(503, 'http_error', 'Сервіс недоступний'))
      .mockResolvedValue(plan({ goal: 'g' }))
    const s = useProject()
    await s.open('p1')
    handlers.get('p1')?.({ run_id: 'r1', seq: 5, at: '', status: 'done' })
    await flushPromises()
    expect(s.loaded).toBe(false)
    expect(s.settleError).toBe('Сервіс недоступний')
    await s.retrySettle()
    expect(get).toHaveBeenCalledTimes(3)
    expect(s.settleError).toBe('')
    expect(s.loaded).toBe(true)
  })

  it('невдалий retry не зупиняє сесію й лишає помилку обробки', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(failedProject())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan())
    vi.spyOn(api.projects, 'retry').mockRejectedValue(
      new ApiError(503, 'http_error', 'Спробуйте пізніше'),
    )
    const s = useProject()
    await s.open('p1')
    await expect(s.retry()).rejects.toThrow('Спробуйте пізніше')
    expect(s.screen).toBe('failed')
    expect(s.progress?.error?.message).toBe('Збій моделі')
    expect(s.progress?.error?.retryable).toBe(true)
  })

  it('обробка впала посеред тесту: екран processing, поки учень не закінчить тест', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(failedProject())
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan({ goal: 'g', quiz: quizView() }))
    vi.spyOn(api.quiz, 'finish').mockResolvedValue(quizView({ finished: true, current: null }))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('processing')
    await s.quizFinish()
    expect(s.screen).toBe('failed')
  })

  it('проєкт, відкритий уже готовим, не показує ready', async () => {
    mockDone(plan({ goal: 'g' }))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('tabs')
  })

  it('open з іншим id скидає стан попереднього проєкту', async () => {
    vi.spyOn(api.projects, 'get')
      .mockResolvedValueOnce(project('running'))
      .mockResolvedValue(project('done', { id: 'p2' }))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan({ goal: 'g' }))
    const s = useProject()
    await s.open('p1')
    handlers.get('p1')?.({ run_id: 'r1', seq: 9, at: '', status: 'running' })
    await s.open('p2')
    expect(s.project?.id).toBe('p2')
    expect(s.screen).toBe('tabs')
    expect(s.progress).toBeNull()
    expect(s.quiz).toBeNull()
  })

  it('open запам’ятовує останній проєкт', async () => {
    mockDone()
    const s = useProject()
    await s.open('p1')
    expect(localStorage.getItem('al:last-project')).toBe('p1')
  })

  it('перемикання проєкту під час submitGoal: план B не чіпається', async () => {
    vi.spyOn(api.projects, 'get').mockImplementation(async (id) => project('done', { id }))
    const planB = plan({ goal: 'ціль B' })
    vi.spyOn(api.plan, 'get').mockImplementation(async (id) =>
      id === 'p2' ? planB : plan({ goal: null }),
    )
    let resolvePut!: (p: Plan) => void
    vi.spyOn(api.plan, 'put').mockImplementation(
      () => new Promise<Plan>((res) => (resolvePut = res)),
    )
    const s = useProject()
    await s.open('p1')
    const pending = s.submitGoal('ціль A')
    await s.open('p2')
    resolvePut(plan({ goal: 'ціль A', quiz: quizView() }))
    await pending
    await flushPromises()
    expect(s.projectId).toBe('p2')
    expect(s.plan).toEqual(planB)
    expect(s.quiz).toBeNull()
    expect(s.screen).toBe('tabs')
  })

  it('перемикання проєкту під час savePrefs не перезаписує план B', async () => {
    vi.spyOn(api.projects, 'get').mockImplementation(async (id) => project('running', { id }))
    const planB = plan({ goal: 'ціль B' })
    vi.spyOn(api.plan, 'get').mockImplementation(async (id) => (id === 'p2' ? planB : plan()))
    let resolvePut!: (p: Plan) => void
    vi.spyOn(api.plan, 'put').mockImplementation(
      () => new Promise<Plan>((res) => (resolvePut = res)),
    )
    const s = useProject()
    await s.open('p1')
    const pending = s.savePrefs({ purpose: 'exam', hours_per_week: 10, deadline: null })
    await s.open('p2')
    resolvePut(plan({ purpose: 'exam' }))
    await pending
    expect(s.plan).toEqual(planB)
  })

  it('close ховає тост попереднього проєкту', async () => {
    mockDone(plan({ goal: 'g' }))
    const s = useProject()
    await s.open('p1')
    useToast().show('Позначено як знайоме', { label: 'Скасувати', run: () => {} })
    s.close()
    expect(useToast().current).toBeNull()
  })

  it('retry перезапускає сесію прогресу з новим проєктом', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('failed'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan())
    vi.spyOn(api.projects, 'retry').mockResolvedValue(project('pending'))
    const s = useProject()
    await s.open('p1')
    expect(s.screen).toBe('failed')
    await s.retry()
    expect(s.screen).toBe('processing')
  })
})

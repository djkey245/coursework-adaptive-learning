import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/endpoints'
import type { Plan, Project, QuizAnswered, QuizView } from '@/api/types'
import { getGoalDraft } from '@/lib/drafts'

vi.mock('@/realtime/echo', () => ({
  onReconnect: () => () => {},
  subscribeProject: () => () => {},
  subscribeQuiz: () => () => {},
}))

import { useProject } from '@/stores/project'
import OnboardingFlow from './OnboardingFlow.vue'

function project(status = 'running'): Project {
  return {
    id: 'p1',
    title: 'Книга',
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

function quiz(over: Partial<QuizView> = {}): QuizView {
  return {
    status: 'ready',
    budget: 6,
    required: null,
    extended: 0,
    finished: false,
    answered: [],
    current: {
      id: 'q1',
      section: 'Розділ',
      stem: 'Що таке змінна?',
      options: ['а', 'б', 'в', 'г'],
    },
    remaining_in_budget: 6,
    ...over,
  }
}

/** N відповідених питань тесту. */
function answered(n: number): QuizAnswered[] {
  return Array.from({ length: n }, (_, i) => ({
    id: `a${i}`,
    section: 'Р',
    stem: `Питання ${i}?`,
    options: ['а', 'б', 'в', 'г'],
    choice: 0,
    correct: true,
    quote: 'цитата',
  }))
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

async function setup(p: Plan, status = 'running') {
  vi.spyOn(api.projects, 'get').mockResolvedValue(project(status))
  vi.spyOn(api.plan, 'get').mockResolvedValue(p)
  const store = useProject()
  await store.open('p1')
  const w = mount(OnboardingFlow)
  await flushPromises()
  return { store, w }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  localStorage.clear()
})
afterEach(() => useProject().close())

describe('OnboardingFlow', () => {
  it('порядок карток: ціль → темп → самооцінка → розділи → питання', async () => {
    const { w } = await setup(plan())
    vi.spyOn(api.plan, 'put').mockResolvedValue(plan({ goal: 'Основи', quiz: quiz() }))
    vi.spyOn(api.plan, 'chapters').mockResolvedValue({ status: 'ok', chapters: [] })
    const goalCard = w.get('[data-test=card-goal]')
    expect(goalCard.find('[data-test=purpose]').exists()).toBe(false)
    await w.get('[data-test=goal-input]').setValue('Основи')
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    const pace = w.get('[data-test=card-pace]')
    expect(pace.findAll('[data-test=hours]')).toHaveLength(4)
    expect(pace.find('[data-test=deadline]').exists()).toBe(true)
    await w.get('[data-test=skip]').trigger('click')
    expect(w.findAll('[data-test=self-level-option]')).toHaveLength(3)
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test=card-chapters]').exists()).toBe(true)
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(w.find('[data-test=quiz-question]').exists()).toBe(true)
    expect(w.text()).toContain('Що таке змінна?')
  })

  it('перезавантаження з ціллю без тесту веде на темп', async () => {
    const { store } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'idle', current: null }) }),
    )
    expect(store.onboardingStep).toBe('pace')
  })

  it('самооцінка зберігається одразу', async () => {
    const { w, store } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'idle', current: null }) }),
    )
    store.onboardingStep = 'level'
    await flushPromises()
    const put = vi
      .spyOn(api.plan, 'put')
      .mockResolvedValue(plan({ goal: 'g', self_level: 'confident' }))
    await w.findAll('[data-test=self-level-option]')[2].trigger('click')
    await flushPromises()
    expect(put).toHaveBeenCalledWith('p1', { self_level: 'confident' })
  })

  it('відомі розділи: вибір зберігається одним запитом на «Далі»', async () => {
    vi.spyOn(api.plan, 'chapters').mockResolvedValue({
      status: 'ok',
      chapters: [
        { anchor: 'toc:v1:1:a', title: 'Розділ 1' },
        { anchor: 'toc:v1:9:b', title: 'Розділ 2' },
      ],
    })
    const { w, store } = await setup(plan({ goal: 'g', quiz: quiz() }))
    store.onboardingStep = 'chapters'
    await flushPromises()
    const put = vi
      .spyOn(api.plan, 'put')
      .mockResolvedValue(plan({ goal: 'g', known_sections: ['toc:v1:9:b'], quiz: quiz() }))
    const chapters = w.findAll('[data-test=chapter]')
    expect(chapters.map((c) => c.text())).toEqual(['Розділ 1', 'Розділ 2'])
    await chapters[1].trigger('click')
    expect(put).not.toHaveBeenCalled()
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(put).toHaveBeenCalledWith('p1', { known_sections: ['toc:v1:9:b'] })
    expect(store.onboardingStep).toBe('quiz')
  })

  it('зміст ще не готовий: «Читаю зміст книги…», крок можна пропустити', async () => {
    vi.spyOn(api.plan, 'chapters').mockResolvedValue({ status: 'not_ready', chapters: [] })
    const { w, store } = await setup(plan({ goal: 'g', quiz: quiz() }))
    store.onboardingStep = 'chapters'
    await flushPromises()
    expect(w.get('[data-test=known-chapters]').text()).toContain('Читаю зміст книги…')
    await w.get('[data-test=skip]').trigger('click')
    expect(store.onboardingStep).toBe('quiz')
  })

  it('«Назад» з темпу повертає ціль із чернеткою', async () => {
    const { w, store } = await setup(plan())
    vi.spyOn(api.plan, 'put').mockResolvedValue(plan({ goal: 'Основи', quiz: quiz() }))
    await w.get('[data-test=goal-input]').setValue('Основи')
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(store.onboardingStep).toBe('pace')
    await w.get('[data-test=back]').trigger('click')
    expect(w.find('[data-test=card-goal]').exists()).toBe(true)
    expect((w.get('[data-test=goal-input]').element as HTMLTextAreaElement).value).toBe('Основи')
  })

  it('чернетка цілі зберігається під час набору', async () => {
    const { w } = await setup(plan())
    await w.get('[data-test=goal-input]').setValue('Чернетка')
    expect(getGoalDraft('p1')).toBe('Чернетка')
  })

  it('без current і status generating — тиха заглушка «Добираю питання…»', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'generating', current: null }) }),
    )
    expect(w.get('[data-test=quiz-stub]').text()).toContain('Добираю питання…')
    expect(w.find('[role=alert]').exists()).toBe(false)
  })

  it('not_ready — заглушка, не помилка', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'not_ready', current: null }) }),
    )
    expect(w.get('[data-test=quiz-stub]').text()).toContain('Добираю питання…')
    expect(w.find('[data-test=quiz-failed]').exists()).toBe(false)
  })

  it('відповідь показує вердикт і цитату, «Далі» веде до наступного питання', async () => {
    const { w, store } = await setup(plan({ goal: 'g', quiz: quiz() }))
    vi.spyOn(api.quiz, 'answer').mockResolvedValue({
      correct: false,
      quote: 'Змінна — ім’я.',
      quiz: quiz({
        current: { id: 'q2', section: 'Р', stem: 'Друге питання?', options: ['а', 'б', 'в', 'г'] },
      }),
    })
    await w.findAll('[data-test=option]')[1].trigger('click')
    await flushPromises()
    expect(store.quiz?.current?.id).toBe('q2')
    expect(w.get('[data-test=verdict]').text()).toBe('Не зовсім')
    expect(w.get('[data-test=quote]').text()).toBe('Змінна — ім’я.')
    expect(w.text()).toContain('Що таке змінна?')
    await w.get('[data-test=next]').trigger('click')
    expect(w.text()).toContain('Друге питання?')
    expect(w.find('[data-test=verdict]').exists()).toBe(false)
  })

  it('усі 12 питань пройдено, книга ще обробляється — «Готуємо ваш шлях», без «Ще питання»', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ current: null, budget: 12, remaining_in_budget: 0 }) }),
    )
    const card = w.get('[data-test=card-wait]')
    expect(card.text()).toContain('Готуємо ваш шлях')
    expect(card.text()).toContain('Книга ще обробляється')
    expect(w.find('[data-test=more]').exists()).toBe(false)
  })

  it('книгу оброблено: «Готуємо ваш шлях» не каже, що книга обробляється', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'unavailable', current: null }) }),
      'done',
    )
    const card = w.get('[data-test=card-wait]')
    expect(card.text()).toContain('Готуємо ваш шлях')
    expect(card.text()).not.toContain('обробляється')
  })

  it('книгу оброблено після 5 обов’язкових: поточне питання доповідаємо, далі — одразу шлях', async () => {
    const { w, store } = await setup(
      plan({ goal: 'g', quiz: quiz({ required: 5, answered: answered(4) }) }),
    )
    expect(store.onboardingStep).toBe('quiz')
    store.project!.book.status = 'done'
    await flushPromises()
    // Питання, що вже на екрані, лишається.
    expect(w.text()).toContain('Що таке змінна?')
    vi.spyOn(api.quiz, 'answer').mockResolvedValue({
      correct: true,
      quote: 'цитата',
      quiz: quiz({
        required: 5,
        answered: answered(5),
        current: { id: 'q2', section: 'Р', stem: 'Нове питання?', options: ['а', 'б', 'в', 'г'] },
      }),
    })
    const finish = vi
      .spyOn(api.quiz, 'finish')
      .mockResolvedValue(quiz({ finished: true, current: null }))
    await w.findAll('[data-test=option]')[0].trigger('click')
    await flushPromises()
    const next = w.get('[data-test=next]')
    expect(next.text()).toBe('До шляху')
    await next.trigger('click')
    await flushPromises()
    expect(finish).toHaveBeenCalled()
    expect(w.text()).not.toContain('Нове питання?')
    expect(store.screen).toBe('tabs')
  })

  it('книгу оброблено до 5 обов’язкових: поточне питання доповідаємо й завершуємо тест', async () => {
    const { w, store } = await setup(
      plan({ goal: 'g', quiz: quiz({ required: 5, answered: answered(1) }) }),
    )
    const finish = vi
      .spyOn(api.quiz, 'finish')
      .mockResolvedValue(quiz({ finished: true, current: null }))
    store.project!.book.status = 'done'
    await flushPromises()
    vi.spyOn(api.quiz, 'answer').mockResolvedValue({
      correct: true,
      quote: 'цитата',
      quiz: quiz({
        required: 5,
        answered: answered(2),
        current: { id: 'q2', section: 'Р', stem: 'Третє питання?', options: ['а', 'б', 'в', 'г'] },
      }),
    })
    await w.findAll('[data-test=option]')[0].trigger('click')
    await flushPromises()
    expect(w.get('[data-test=next]').text()).toBe('До шляху')
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(finish).toHaveBeenCalled()
    expect(store.screen).toBe('tabs')
  })

  it('книгу оброблено, обов’язкові пройдено, а питання на екрані немає: тест завершується сам', async () => {
    const { store } = await setup(
      plan({
        goal: 'g',
        quiz: quiz({ current: null, required: 5, answered: answered(5), remaining_in_budget: 7 }),
      }),
    )
    const finish = vi
      .spyOn(api.quiz, 'finish')
      .mockResolvedValue(quiz({ finished: true, current: null }))
    store.project!.book.status = 'done'
    await flushPromises()
    expect(finish).toHaveBeenCalledTimes(1)
    expect(store.screen).toBe('tabs')
  })

  it('failed → «Не вдалося підготувати питання» і «Повторити» викликає quizMore', async () => {
    const { w } = await setup(plan({ goal: 'g', quiz: quiz({ status: 'failed', current: null }) }))
    expect(w.get('[data-test=quiz-failed]').text()).toContain('Не вдалося підготувати питання')
    const more = vi
      .spyOn(api.quiz, 'more')
      .mockResolvedValue(quiz({ status: 'generating', current: null }))
    await w.get('[data-test=retry]').trigger('click')
    await flushPromises()
    expect(more).toHaveBeenCalled()
  })

  it('idle-тест: тиха заглушка «Добираю питання…»', async () => {
    vi.spyOn(api.quiz, 'get').mockResolvedValue(quiz({ status: 'idle', current: null }))
    const { w } = await setup(plan({ goal: 'g', quiz: quiz({ status: 'idle', current: null }) }))
    await w.vm.$nextTick()
    const { store } = { store: useProject() }
    store.onboardingStep = 'quiz'
    await flushPromises()
    expect(w.get('[data-test=quiz-stub]').text()).toContain('Добираю питання…')
  })

  it('обробка книги впала: лише «Досить», без «Ще питання» і «Повторити»', async () => {
    const failedPlan = plan({ goal: 'g', quiz: quiz({ current: null, remaining_in_budget: 0 }) })
    const { w, store } = await setup(failedPlan, 'failed')
    expect(store.quizActive).toBe(true)
    expect(w.find('[data-test=more]').exists()).toBe(false)
    expect(w.find('[data-test=retry]').exists()).toBe(false)
    const finish = vi
      .spyOn(api.quiz, 'finish')
      .mockResolvedValue(quiz({ finished: true, current: null }))
    await w.get('[data-test=enough]').trigger('click')
    await flushPromises()
    expect(finish).toHaveBeenCalled()
    expect(store.screen).toBe('failed')
  })

  it('обробка впала й тест у статусі failed: теж лише «Досить»', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'failed', current: null }) }),
      'failed',
    )
    expect(w.find('[data-test=retry]').exists()).toBe(false)
    expect(w.find('[data-test=enough]').exists()).toBe(true)
  })

  it('збій пакета при живій обробці: «Повторити» і «Досить»', async () => {
    const { w } = await setup(plan({ goal: 'g', quiz: quiz({ status: 'failed', current: null }) }))
    expect(w.find('[data-test=retry]').exists()).toBe(true)
    expect(w.find('[data-test=enough]').exists()).toBe(true)
  })

  it('unavailable → пропуск тесту: «Готуємо ваш шлях»', async () => {
    const { w } = await setup(
      plan({ goal: 'g', quiz: quiz({ status: 'unavailable', current: null }) }),
    )
    expect(w.find('[data-test=card-wait]').exists()).toBe(true)
  })

  it('на заглушці «Добираю питання…» опитує сервер кожні 4 секунди', async () => {
    vi.useFakeTimers()
    try {
      const getQuiz = vi
        .spyOn(api.quiz, 'get')
        .mockResolvedValue(quiz({ status: 'generating', current: null }))
      const { w } = await setup(
        plan({ goal: 'g', quiz: quiz({ status: 'generating', current: null }) }),
      )
      expect(w.find('[data-test=quiz-stub]').exists()).toBe(true)
      const callsBefore = getQuiz.mock.calls.length
      await vi.advanceTimersByTimeAsync(4000)
      await flushPromises()
      expect(getQuiz.mock.calls.length).toBeGreaterThan(callsBefore)
    } finally {
      vi.useRealTimers()
    }
  })
})

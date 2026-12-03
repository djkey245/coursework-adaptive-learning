import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Plan, Project, QuizQuestion, Roadmap, RunProgress } from '@/api/types'
import { getGoalDraft } from '@/lib/drafts'
import BaseQuestions from './BaseQuestions.vue'
import BookReady from './BookReady.vue'
import ProgressAside from './ProgressAside.vue'
import QuizQuestionCard from './QuizQuestion.vue'

afterEach(() => localStorage.clear())

const project: Project = {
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
    status: 'running',
    progress: {},
  },
}

const prog = (over: Partial<RunProgress> = {}): RunProgress => ({
  run_id: 'r',
  seq: 1,
  at: '2026-11-30T10:00:00Z',
  status: 'running',
  step_count: 10,
  steps_done: 4,
  ...over,
})

describe('ProgressAside', () => {
  it('завжди показує етап і час в одному рядку', () => {
    const w = mount(ProgressAside, {
      props: {
        project,
        progress: prog({
          stage: 'knowledge',
          active: [{ step: 'extract' }] as RunProgress['active'],
        }),
        eta: '≈ 2 хв',
      },
    })
    expect(w.get('[data-test=stage]').text()).toBe('Знаходжу теми й ідеї')
    expect(w.get('[data-test=eta]').text()).toBe('≈ 2 хв')
    const empty = mount(ProgressAside, { props: { project, progress: null, eta: '' } })
    expect(empty.get('[data-test=stage]').text()).toBe('Готуємося до обробки')
  })

  it('aria-live лише на назві етапу, щосекундний таймер не озвучується', () => {
    const w = mount(ProgressAside, { props: { project, progress: prog(), eta: '≈ 2 хв' } })
    expect(w.get('[data-test=stage]').element.closest('[aria-live]')).not.toBeNull()
    expect(w.get('[data-test=eta]').element.closest('[aria-live]')).toBeNull()
  })

  it('кроки й лічильники сховані за «Деталі», кнопка розкриває їх', async () => {
    const w = mount(ProgressAside, {
      props: {
        project,
        progress: prog({ counts: { chunks: 12, spheres: 3 }, stage: 'knowledge' }),
        eta: '',
      },
    })
    expect(w.find('[data-test=steps]').exists()).toBe(false)
    const btn = w.get('[data-test=details-toggle]')
    expect(btn.text()).toBe('Деталі')
    expect(btn.attributes('aria-expanded')).toBe('false')
    await btn.trigger('click')
    expect(btn.attributes('aria-expanded')).toBe('true')
    expect(w.get('[data-test=counts]').text()).toBe('12 фрагментів3 теми')
    expect(w.findAll('[data-test=steps] li')).toHaveLength(6)
  })

  it('після done: «Книгу оброблено», без підказки й зміни профілю', async () => {
    const w = mount(ProgressAside, {
      props: { project, progress: prog({ status: 'done', steps_done: 10 }), eta: '' },
    })
    expect(w.get('[data-test=stage]').text()).toBe('Книгу оброблено')
    await w.get('[data-test=details-toggle]').trigger('click')
    expect(w.text()).not.toContain('обробка триває')
    expect(w.find('[data-test=wrong-profile]').exists()).toBe(false)
    expect(w.get('[data-test=profile]').text()).toContain('загальний')
  })

  it('«Це не так» повідомляє про бажання змінити профіль', async () => {
    const w = mount(ProgressAside, { props: { project, progress: null, eta: '' } })
    await w.get('[data-test=details-toggle]').trigger('click')
    expect(w.get('[data-test=profile]').text()).toContain('загальний')
    await w.get('[data-test=wrong-profile]').trigger('click')
    expect(w.emitted('wrongProfile')).toHaveLength(1)
  })

  it('смужка відображає частку виконаних кроків', () => {
    const w = mount(ProgressAside, { props: { project, progress: prog(), eta: '' } })
    expect(w.get('[role=progressbar]').attributes('aria-valuenow')).toBe('40')
  })
})

describe('QuizQuestion', () => {
  const question: QuizQuestion = {
    id: 'q1',
    section: 'Розділ',
    stem: 'Що таке змінна?',
    options: ['а', 'б', 'в', 'г'],
  }

  it('після відповіді показує вердикт і цитату, «Далі» ідe далі', async () => {
    const w = mount(QuizQuestionCard, {
      props: { question, answer: async () => ({ correct: false, quote: 'Змінна — ім’я.' }) },
    })
    expect(w.findAll('[data-test=option]')).toHaveLength(4)
    expect(w.find('[data-test=result]').exists()).toBe(false)
    await w.findAll('[data-test=option]')[2].trigger('click')
    await flushPromises()
    expect(w.get('[data-test=verdict]').text()).toBe('Не зовсім')
    expect(w.get('[data-test=quote]').text()).toBe('Змінна — ім’я.')
    await w.get('[data-test=next]').trigger('click')
    expect(w.emitted('next')).toHaveLength(1)
  })

  it('правильна відповідь: «Правильно»; повторний клік ігнорується', async () => {
    let calls = 0
    const w = mount(QuizQuestionCard, {
      props: {
        question,
        answer: async () => {
          calls++
          return { correct: true, quote: '' }
        },
      },
    })
    await w.findAll('[data-test=option]')[0].trigger('click')
    await flushPromises()
    await w.findAll('[data-test=option]')[1].trigger('click')
    expect(calls).toBe(1)
    expect(w.get('[data-test=verdict]').text()).toBe('Правильно')
  })
})

describe('BookReady', () => {
  const roadmap: Roadmap = {
    run_id: 'r',
    goal: 'g',
    targets: [],
    stages: [
      { index: 0, sphere_ids: ['a'], minutes: 60 },
      { index: 1, sphere_ids: ['b'], minutes: 60 },
    ],
    weeks: [
      { index: 0, minutes: 60, stage_indices: [0] },
      { index: 1, minutes: 60, stage_indices: [1] },
      { index: 2, minutes: 0, stage_indices: [] },
    ],
    total_minutes: 2640,
  }
  const base = { project, roadmap, counts: { spheres: 7, units: 31 }, hoursPerWeek: 5 }

  it('факти, загальний час і тижні', () => {
    const w = mount(BookReady, { props: { ...base, before: null } })
    expect(w.get('[data-test=facts]').text()).toBe('7тем2етапи31ідея')
    expect(w.get('[data-test=total]').text()).toContain('44 год')
    expect(w.get('[data-test=weeks]').text()).toContain('3 тижні')
    expect(w.find('[data-test=before-after]').exists()).toBe(false)
  })

  it('кількість тем — з графа (після злиття), якщо він уже є', () => {
    const w = mount(BookReady, { props: { ...base, spheres: 6, before: null } })
    expect(w.get('[data-test=facts]').text()).toBe('6тем2етапи31ідея')
  })

  it('порівняння «до/після» лише коли значення відрізняється', () => {
    const differs = mount(BookReady, { props: { ...base, before: 2820 } })
    expect(differs.get('[data-test=before-after]').text()).toContain('≈ 44 год замість 47 год')
    const same = mount(BookReady, { props: { ...base, before: 2640 } })
    expect(same.find('[data-test=before-after]').exists()).toBe(false)
  })

  it('резюме тесту: «Знаєте N тем, повторити M, підтягнути K»', () => {
    const withMastery: Roadmap = {
      ...roadmap,
      mastery: {
        known: ['a', 'b', 'c', 'd', 'e'],
        review: ['x', 'y'],
        focus: ['z'],
        answered: 8,
        unresolved: 0,
      },
    }
    const w = mount(BookReady, { props: { ...base, roadmap: withMastery, before: null } })
    expect(w.get('[data-test=mastery]').text()).toBe('Знаєте 5 тем, повторити 2, підтягнути 1')
    const none = mount(BookReady, { props: { ...base, before: null } })
    expect(none.find('[data-test=mastery]').exists()).toBe(false)
  })

  it('«Відкрити шлях» емітить open', async () => {
    const w = mount(BookReady, { props: { ...base, before: null } })
    await w.get('[data-test=open-path]').trigger('click')
    expect(w.emitted('open')).toHaveLength(1)
  })
})

describe('BaseQuestions', () => {
  const plan: Plan = {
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
  }

  it('вибір мети й годин одразу емітить save із повним набором', async () => {
    const w = mount(BaseQuestions, { props: { projectId: 'p1', plan } })
    await w.findAll('[data-test=purpose]')[0].trigger('click')
    expect(w.emitted('save')![0][0]).toEqual({ purpose: 'exam', hours_per_week: 5, deadline: null })
    await w.findAll('[data-test=hours]')[2].trigger('click')
    expect(w.emitted('save')![1][0]).toEqual({
      purpose: 'exam',
      hours_per_week: 10,
      deadline: null,
    })
  })

  it('свій варіант годин і термін', async () => {
    const w = mount(BaseQuestions, { props: { projectId: 'p1', plan } })
    await w.get('[data-test=hours-custom]').setValue('7')
    expect(w.emitted('save')!.at(-1)![0]).toMatchObject({ hours_per_week: 7 })
    await w.get('[data-test=deadline]').setValue('2099-01-31')
    expect(w.emitted('save')!.at(-1)![0]).toMatchObject({
      hours_per_week: 7,
      deadline: '2099-01-31',
    })
  })

  it('мінімальний термін — сьогодні за місцевим часом, а не за UTC', () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date(2026, 11, 1, 0, 30))
    try {
      const w = mount(BaseQuestions, { props: { projectId: 'p1', plan } })
      expect(w.get('[data-test=deadline]').attributes('min')).toBe('2026-12-01')
    } finally {
      vi.useRealTimers()
    }
  })

  it('режим step рендерить свою групу', () => {
    const purpose = mount(BaseQuestions, { props: { projectId: 'p1', plan, step: 'purpose' } })
    expect(purpose.findAll('[data-test=purpose]')).toHaveLength(4)
    expect(purpose.find('[data-test=hours]').exists()).toBe(false)
    expect(purpose.find('[data-test=deadline]').exists()).toBe(false)
    expect(purpose.find('[data-test=goal-input]').exists()).toBe(false)
    // Години й термін — одна картка (ADR-0026).
    const pace = mount(BaseQuestions, { props: { projectId: 'p1', plan, step: 'pace' } })
    expect(pace.findAll('[data-test=hours]')).toHaveLength(4)
    expect(pace.find('[data-test=deadline]').exists()).toBe(true)
    expect(pace.find('[data-test=purpose]').exists()).toBe(false)
    expect(pace.find('[data-test=goal-input]').exists()).toBe(false)
  })

  it('ціль зберігається чернеткою за ключем проєкту', async () => {
    const w = mount(BaseQuestions, { props: { projectId: 'p1', plan } })
    await w.get('[data-test=goal-input]').setValue('Основи')
    expect(getGoalDraft('p1')).toBe('Основи')
    await w.findAll('[data-test=suggestion]')[0].trigger('click')
    expect(getGoalDraft('p1')).toBe('Уся книга')
  })
})

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Plan, Project } from '@/api/types'
import { createAppRouter } from '@/router'

vi.mock('@/realtime/echo', () => ({
  onReconnect: () => () => {},
  subscribeProject: () => () => {},
  subscribeQuiz: () => () => {},
}))

import { useAuth } from '@/stores/auth'
import { useProject } from '@/stores/project'

function project(status: string, over: Partial<Project['book']> = {}): Project {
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
      ...over,
    },
  }
}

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

async function mountAt(path: string) {
  const router = createAppRouter(createMemoryHistory())
  useAuth().user = { id: 1, email: 'a@b.c', name: 'A' }
  useAuth().ready = true
  await router.push(path)
  const { default: App } = await import('@/App.vue')
  const w = mount(App, { global: { plugins: [router] }, attachTo: document.body })
  await flushPromises()
  return { w, router }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  localStorage.clear()
})
afterEach(() => {
  useProject().close()
  document.body.innerHTML = ''
})

describe('ProjectView', () => {
  it('книга в обробці → панель і базові питання', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=processing]').exists()).toBe(true)
    expect(w.find('[data-test=onboarding]').exists()).toBe(true)
    expect(w.find('[data-test=card-goal]').exists()).toBe(true)
  })

  it('готова книга з ціллю → вкладки', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue({ ...plan, goal: 'g' })
    vi.spyOn(api.plan, 'roadmap').mockResolvedValue({
      run_id: 'r',
      goal: 'g',
      targets: [],
      stages: [],
    })
    vi.spyOn(api.book, 'graph').mockResolvedValue({
      tree: [],
      spheres: [],
      units: [],
      edges: [],
      associations: [],
    })
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=project-tabs]').exists()).toBe(true)
  })

  it('готова книга без цілі → картка цілі; відправка веде до карток і тесту', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    const put = vi.spyOn(api.plan, 'put').mockResolvedValue({
      ...plan,
      goal: 'Основи',
      quiz: {
        status: 'ready',
        budget: 6,
        required: null,
        extended: 0,
        finished: false,
        answered: [],
        current: { id: 'q1', section: 'Р', stem: 'Питання?', options: ['а', 'б', 'в', 'г'] },
        remaining_in_budget: 6,
      },
    })
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=card-goal]').exists()).toBe(true)
    await w.get('[data-test=goal-input]').setValue('Основи')
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(put).toHaveBeenCalledWith('p1', { goal: 'Основи' })
    expect(w.find('[data-test=card-pace]').exists()).toBe(true)
  })

  it('goal_unclear після тесту → картка цілі; нова ціль веде далі', async () => {
    const finished = {
      status: 'ready' as const,
      budget: 6,
      required: null,
      extended: 0,
      finished: true,
      answered: [],
      current: null,
      remaining_in_budget: 0,
    }
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('done'))
    vi.spyOn(api.plan, 'get').mockResolvedValue({ ...plan, goal: 'Python', quiz: finished })
    vi.spyOn(api.book, 'graph').mockResolvedValue({
      tree: [],
      spheres: [],
      units: [],
      edges: [],
      associations: [],
    })
    const roadmap = vi
      .spyOn(api.plan, 'roadmap')
      .mockRejectedValueOnce(new ApiError(409, 'goal_unclear', 'Ціль потрібно уточнити'))
      .mockResolvedValue({ run_id: 'r', goal: 'Списки в Python', targets: [], stages: [] })
    const put = vi
      .spyOn(api.plan, 'put')
      .mockResolvedValue({ ...plan, goal: 'Списки в Python', quiz: finished })
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=card-wait]').exists()).toBe(false)
    expect(w.find('[data-test=card-goal]').exists()).toBe(true)
    expect(w.text()).toContain('Ціль потрібно уточнити')
    await w.get('[data-test=goal-input]').setValue('Списки в Python')
    await w.get('[data-test=next]').trigger('click')
    await flushPromises()
    expect(put).toHaveBeenCalledWith('p1', { goal: 'Списки в Python' })
    expect(roadmap).toHaveBeenCalledTimes(2)
    expect(w.find('[data-test=project-tabs]').exists()).toBe(true)
  })

  it('обробка завершилась посеред карток → панель прогресу лишається з «Книгу оброблено»', async () => {
    const active = {
      status: 'ready' as const,
      budget: 6,
      required: null,
      extended: 0,
      finished: false,
      answered: [],
      current: { id: 'q1', section: 'Р', stem: 'Питання?', options: ['а', 'б', 'в', 'г'] },
      remaining_in_budget: 6,
    }
    const get = vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue({ ...plan, goal: 'g', quiz: active })
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=processing]').exists()).toBe(true)
    get.mockResolvedValue(project('done'))
    useProject().project!.book.status = 'done'
    await flushPromises()
    expect(useProject().screen).toBe('quiz')
    expect(w.find('[data-test=processing]').exists()).toBe(true)
    expect(w.get('[data-test=stage]').text()).toBe('Книгу оброблено')
    expect(w.find('.pv-run').exists()).toBe(true)
  })

  it('failed + retryable → «Спробувати ще раз» викликає retry', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(
      project('failed', {
        progress: {
          run_id: 'r',
          seq: 3,
          at: '',
          status: 'failed',
          error: { code: 'x', message: 'Збій моделі', retryable: true },
        },
      }),
    )
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    const retry = vi.spyOn(api.projects, 'retry').mockResolvedValue(project('pending'))
    const { w } = await mountAt('/projects/p1')
    expect(w.get('[data-test=failed]').text()).toContain('Збій моделі')
    await w.get('[data-test=retry]').trigger('click')
    await flushPromises()
    expect(retry).toHaveBeenCalledWith('p1')
    expect(w.find('[data-test=processing]').exists()).toBe(true)
  })

  it('failed без retry → «Завантажити книгу знову» відкриває завантаження', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(
      project('failed', {
        progress: {
          run_id: 'r',
          seq: 3,
          at: '',
          status: 'failed',
          error: { code: 'x', message: 'Скан без тексту', retryable: false },
        },
      }),
    )
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    const { w } = await mountAt('/projects/p1')
    expect(w.find('[data-test=retry]').exists()).toBe(false)
    await w.get('[data-test=reupload]').trigger('click')
    expect(w.find('[data-test=upload]').exists()).toBe(true)
  })

  it('«Це не так» → 409 reupload_required відкриває завантаження з протилежним профілем', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    const reprocess = vi
      .spyOn(api.projects, 'reprocess')
      .mockRejectedValue(new ApiError(409, 'reupload_required', 'Завантажте знову'))
    const { w } = await mountAt('/projects/p1')
    await w.get('[data-test=details-toggle]').trigger('click')
    await w.get('[data-test=wrong-profile]').trigger('click')
    await flushPromises()
    expect(reprocess).toHaveBeenCalledWith('p1', 'humanities')
    expect(w.find('[data-test=upload]').exists()).toBe(true)
  })

  it('після повторного завантаження пропонує видалити старий проєкт', async () => {
    vi.spyOn(api.projects, 'get').mockResolvedValue(project('running'))
    vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
    vi.spyOn(api.projects, 'reprocess').mockRejectedValue(
      new ApiError(409, 'reupload_required', 'Завантажте знову'),
    )
    const create = vi
      .spyOn(api.projects, 'create')
      .mockResolvedValue({ ...project('pending'), id: 'p2' })
    const remove = vi.spyOn(api.projects, 'remove').mockResolvedValue(undefined)
    const { w, router } = await mountAt('/projects/p1')
    await w.get('[data-test=details-toggle]').trigger('click')
    await w.get('[data-test=wrong-profile]').trigger('click')
    await flushPromises()
    const input = w.get('input[type=file]')
    Object.defineProperty(input.element, 'files', {
      value: [new File(['x'], 'b.pdf', { type: 'application/pdf' })],
      configurable: true,
    })
    await input.trigger('change')
    await flushPromises()
    expect(create).toHaveBeenCalledWith(
      expect.any(File),
      { profile: 'humanities' },
      expect.any(Function),
    )
    expect(w.find('[data-test=swap]').exists()).toBe(true)
    await w.get('[data-test=swap-delete]').trigger('click')
    await flushPromises()
    expect(remove).toHaveBeenCalledWith('p1')
    expect(router.currentRoute.value.path).toBe('/projects/p2/path')
  })

  it('помилка відкриття показує повідомлення з повтором', async () => {
    vi.spyOn(api.projects, 'get').mockRejectedValue(
      new ApiError(404, 'not_found', 'Проєкт не знайдено'),
    )
    const { w } = await mountAt('/projects/p1')
    expect(w.get('[data-test=load-error]').text()).toContain('Проєкт не знайдено')
  })
})

import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api } from '@/api/endpoints'
import type { Graph, Plan, Project, Roadmap, SphereCard } from '@/api/types'
import { createAppRouter } from '@/router'

vi.mock('@/realtime/echo', () => ({
  onReconnect: () => () => {},
  subscribeProject: () => () => {},
  subscribeQuiz: () => () => {},
}))

import { useAuth } from '@/stores/auth'
import { useProject } from '@/stores/project'
import { useToast } from '@/stores/toast'

const project: Project = {
  id: 'p1',
  title: 'Книга',
  created_at: null,
  updated_at: null,
  plan: { goal: 'g', has_roadmap: true },
  book: {
    run_id: 'r',
    profile: 'default',
    p_humanities: null,
    estimate: null,
    status: 'done',
    progress: {},
  },
}

const plan: Plan = {
  goal: 'g',
  purpose: null,
  hours_per_week: 5,
  deadline: null,
  targets: [],
  needs_clarification: false,
  self_level: null,
  known_sections: [],
  overrides: { known: ['s9'] },
  quiz: null,
}

const sphere = (id: string, name: string, doc: string | null = null) => ({
  id,
  name,
  description: `Опис ${name}`,
  book_order: 1,
  doc_node_id: doc,
  unit_count: 2,
})

const graph: Graph = {
  tree: [{ id: 'n1', level: 1, page_start: 1, page_end: 9, parent_id: null, title: 'Границі' }],
  spheres: [sphere('s1', 'Перша', 'n1'), sphere('s2', 'Друга', 'n1'), sphere('s9', 'Відома')],
  units: [],
  edges: [],
  associations: [],
}

function roadmap(over: Partial<Roadmap> = {}): Roadmap {
  return {
    run_id: 'r',
    goal: 'g',
    targets: [],
    stages: [{ index: 0, sphere_ids: ['s1', 's2'], minutes: 90, title: 'РОЗДІЛ 1' }],
    total_minutes: 90,
    ...over,
  }
}

const card: SphereCard = {
  sphere: sphere('s1', 'Перша'),
  units: [
    {
      id: 'u1',
      sphere_id: 's1',
      chunk_id: null,
      type: 'definition',
      text: 'Текст ідеї',
      quote: 'Цитата з книги',
      page_start: 3,
      page_end: 4,
    },
  ],
  prerequisites: [],
  dependents: [{ id: 's2', name: 'Друга' }],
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
  vi.spyOn(api.projects, 'get').mockResolvedValue(project)
  vi.spyOn(api.plan, 'get').mockResolvedValue(plan)
  vi.spyOn(api.plan, 'roadmap').mockResolvedValue(roadmap())
  vi.spyOn(api.book, 'graph').mockResolvedValue(graph)
  vi.spyOn(api.book, 'sphere').mockResolvedValue(card)
})
afterEach(() => {
  useProject().close()
  useToast().hide()
  document.body.innerHTML = ''
})

describe('вкладка «Шлях»', () => {
  it('/projects/p1 веде на /path; показує наступну тему, етап із назвою параграфа й блок «Вже знаю»', async () => {
    const { w, router } = await mountAt('/projects/p1')
    expect(router.currentRoute.value.path).toBe('/projects/p1/path')
    const next = w.get('[data-test=next-topic]')
    expect(next.text()).toContain('Перша')
    expect(next.text()).toContain('етап 1 з 1')
    expect(next.text()).toContain('1 год 30 хв')
    expect(next.text()).toContain('2 ідеї')
    expect(w.get('[data-test=stage-head]').text()).toContain('Границі')
    expect(w.get('[data-test=known-block]').text()).toContain('Вже знаю поза шляхом (1)')
    expect(w.get('[data-test=stat]').text()).toContain('33%')
  })

  it('інші вкладки показують заглушки', async () => {
    const { w } = await mountAt('/projects/p1/map')
    expect(w.find('[data-test=tab-map]').exists()).toBe(true)
    expect(w.findAll('[data-test=tabbar] a')).toHaveLength(4)
  })

  it('«Я це вже знаю» надсилає відмітку, тост і оновлює роадмап', async () => {
    const known = vi
      .spyOn(api.plan, 'known')
      .mockResolvedValue({ overrides: { known: ['s9', 's1'] } })
    const { w } = await mountAt('/projects/p1/path')
    const road = vi.mocked(api.plan.roadmap)
    road.mockClear()
    await w.get('[data-test=next-know]').trigger('click')
    await flushPromises()
    expect(known).toHaveBeenCalledWith('p1', ['s1'], true)
    expect(road).toHaveBeenCalledOnce()
    expect(useToast().current?.text).toBe('Позначено як знайоме')
  })

  it('«Я це вже знаю»: тема лишається в етапі з позначкою, наступна — інша, одразу', async () => {
    const known = vi
      .spyOn(api.plan, 'known')
      .mockResolvedValue({ overrides: { known: ['s9', 's1'] } })
    const { w } = await mountAt('/projects/p1/path')
    await w.get('[data-test=next-know]').trigger('click')
    expect(w.get('[data-test=next-topic]').text()).toContain('Друга')
    const topics = w.findAll('[data-test=topic]')
    expect(topics).toHaveLength(2)
    expect(topics[0].classes()).toContain('known')
    expect(known).toHaveBeenCalledTimes(1)
    await flushPromises()
  })

  it('?topic= відкриває шторку теми; закриття прибирає query', async () => {
    const { w, router } = await mountAt('/projects/p1/path?topic=s1')
    expect(api.book.sphere).toHaveBeenCalledWith('p1', 's1')
    const sheet = w.get('[data-test=sheet]')
    expect(sheet.attributes('role')).toBe('dialog')
    expect(sheet.text()).toContain('Текст ідеї')
    expect(sheet.text()).toContain('с. 3–4')
    expect(sheet.get('q').text()).toBe('Цитата з книги')
    await w.get('[data-test=topic-rel]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.topic).toBe('s2')
    await w.get('[data-test=sheet-close]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.topic).toBeUndefined()
    expect(w.find('[data-test=sheet]').exists()).toBe(false)
  })

  it('«Темп і термін» — BaseQuestions без заголовка обробки й без цілі', async () => {
    const { w } = await mountAt('/projects/p1/path')
    await w.get('[data-test=menu]').trigger('click')
    await w.get('[data-test=menu-prefs]').trigger('click')
    const sheet = w.get('[data-test=prefs-sheet]')
    expect(sheet.text()).toContain('Темп і термін')
    expect(sheet.text()).not.toContain('Поки книга обробляється')
    expect(sheet.find('[data-test=goal-form]').exists()).toBe(false)
  })

  it('меню закривається на Esc і клік поза ним', async () => {
    const { w } = await mountAt('/projects/p1/path')
    await w.get('[data-test=menu]').trigger('click')
    expect(w.find('[data-test=menu-list]').exists()).toBe(true)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(w.find('[data-test=menu-list]').exists()).toBe(false)
    await w.get('[data-test=menu]').trigger('click')
    document.body.click()
    await flushPromises()
    expect(w.find('[data-test=menu-list]').exists()).toBe(false)
  })

  it('Esc закриває лише верхню шторку', async () => {
    const { w, router } = await mountAt('/projects/p1/path?topic=s1')
    await w.get('[data-test=menu]').trigger('click')
    await w.get('[data-test=menu-prefs]').trigger('click')
    expect(w.findAll('[data-test=sheet]')).toHaveLength(2)
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(w.findAll('[data-test=sheet]')).toHaveLength(1)
    expect(router.currentRoute.value.query.topic).toBe('s1')
  })

  it('Esc закриває шторку', async () => {
    const { w, router } = await mountAt('/projects/p1/path?topic=s1')
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }))
    await flushPromises()
    expect(router.currentRoute.value.query.topic).toBeUndefined()
    expect(w.find('[data-test=sheet]').exists()).toBe(false)
  })

  it('усі теми етапів відмічені → повідомлення, етапи лишаються', async () => {
    vi.mocked(api.plan.get).mockResolvedValue({ ...plan, overrides: { known: ['s1', 's2'] } })
    const { w } = await mountAt('/projects/p1/path')
    expect(w.get('[data-test=path-empty]').text()).toContain('Усі теми шляху позначено як знайомі')
    expect(w.findAll('[data-test=topic]')).toHaveLength(2)
    expect(w.find('[data-test=known-block]').exists()).toBe(false)
  })

  it('порожній шлях → «У шляху немає тем»', async () => {
    vi.mocked(api.plan.roadmap).mockResolvedValue(roadmap({ stages: [] }))
    const { w } = await mountAt('/projects/p1/path')
    expect(w.get('[data-test=path-empty]').text()).toContain('У шляху немає тем')
    expect(w.find('[data-test=known-block]').exists()).toBe(true)
  })

  it('попередження й fits_deadline=false показуються плашкою', async () => {
    vi.mocked(api.plan.roadmap).mockResolvedValue(
      roadmap({ warnings: ['Забагато тем'], fits_deadline: false }),
    )
    const { w } = await mountAt('/projects/p1/path')
    const t = w.get('[data-test=path-warnings]').text()
    expect(t).toContain('Забагато тем')
    expect(t).toContain('не вкладається у термін')
  })

  it('?skill= підсвічує теми навички й дає прибрати підсвічування', async () => {
    vi.spyOn(api.book, 'skills').mockResolvedValue([
      { id: 'k1', ordinal: 1, name: 'Границі', description: '', sphere_ids: ['s2'] },
    ])
    const { w, router } = await mountAt('/projects/p1/path?skill=k1')
    expect(w.get('[data-test=skill-chip]').text()).toContain('Навичка: Границі')
    const topics = w.findAll('[data-test=topic]')
    expect(topics.map((t) => t.classes().includes('hl'))).toEqual([false, true])
    await w.get('[data-test=skill-chip] button').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.skill).toBeUndefined()
    expect(w.find('[data-test=skill-chip]').exists()).toBe(false)
  })

  it('видалення проєкту: підтвердження → remove → бібліотека', async () => {
    const remove = vi.spyOn(api.projects, 'remove').mockResolvedValue(undefined)
    const { w, router } = await mountAt('/projects/p1/path')
    await w.get('[data-test=menu]').trigger('click')
    await w.get('[data-test=menu-delete]').trigger('click')
    expect(w.get('[data-test=delete-dialog]').text()).toContain('Видалити проєкт «Книга»?')
    expect(remove).not.toHaveBeenCalled()
    await w.get('[data-test=delete-confirm]').trigger('click')
    await flushPromises()
    expect(remove).toHaveBeenCalledWith('p1')
    expect(router.currentRoute.value.path).toBe('/')
  })

  it('перейменування: Enter → PATCH', async () => {
    const rename = vi.spyOn(api.projects, 'rename').mockResolvedValue({ ...project, title: 'Нова' })
    const { w } = await mountAt('/projects/p1/path')
    await w.get('[data-test=title]').trigger('click')
    const input = w.get('[data-test=title-input]')
    await input.setValue('Нова')
    await input.trigger('keydown', { key: 'Enter' })
    await flushPromises()
    expect(rename).toHaveBeenCalledWith('p1', 'Нова')
    expect(w.get('[data-test=title]').text()).toBe('Нова')
  })
})

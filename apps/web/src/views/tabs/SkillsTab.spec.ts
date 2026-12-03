import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api } from '@/api/endpoints'
import type { Graph, Plan, Project, Roadmap, SkillInfo } from '@/api/types'
import { createAppRouter } from '@/router'

vi.mock('@/realtime/echo', () => ({
  onReconnect: () => () => {},
  subscribeProject: () => () => {},
  subscribeQuiz: () => () => {},
}))

import { useAuth } from '@/stores/auth'
import { useProject } from '@/stores/project'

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
  overrides: {},
  quiz: null,
}
const sphere = (id: string, name: string) => ({
  id,
  name,
  description: '',
  book_order: 1,
  doc_node_id: null,
  unit_count: 1,
})
const graph: Graph = {
  tree: [],
  spheres: [sphere('s1', 'Перша'), sphere('s2', 'Друга')],
  units: [],
  edges: [],
  associations: [],
}
const skills: SkillInfo[] = [
  { id: 'k2', ordinal: 2, name: 'Друга навичка', description: 'Опис 2', sphere_ids: ['s2'] },
  { id: 'k1', ordinal: 1, name: 'Перша навичка', description: 'Опис 1', sphere_ids: ['s1', 's2'] },
]
const roadmap: Roadmap = {
  run_id: 'r',
  goal: 'g',
  targets: [],
  stages: [{ index: 0, sphere_ids: ['s1'], minutes: 30, title: 'Р' }],
  skills: [{ skill_id: 'k1', now: 0.25, after: 1 }],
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
  vi.spyOn(api.plan, 'roadmap').mockResolvedValue(roadmap)
  vi.spyOn(api.book, 'graph').mockResolvedValue(graph)
  vi.spyOn(api.book, 'skills').mockResolvedValue(skills)
})
afterEach(() => {
  useProject().close()
  document.body.innerHTML = ''
})

describe('вкладка «Навички»', () => {
  it('картки відсортовані за ordinal; навичка без запису — «Поза ціллю»', async () => {
    const { w } = await mountAt('/projects/p1/skills')
    const cards = w.findAll('[data-test=skill-card]')
    expect(cards.map((c) => c.get('h2').text())).toEqual(['Перша навичка', 'Друга навичка'])
    expect(cards[0].text()).toContain('25%')
    expect(cards[1].text()).toContain('Поза ціллю')
  })

  it('порожній список навичок — пояснення', async () => {
    vi.spyOn(api.book, 'skills').mockResolvedValue([])
    const { w } = await mountAt('/projects/p1/skills')
    const empty = w.get('[data-test=skills-empty]')
    expect(empty.text()).toContain('Для цієї книги навички ще не згенеровано')
    expect(empty.text()).toContain('до появи кроку навичок')
  })

  it('помилка завантаження — «Повторити»', async () => {
    const spy = vi.spyOn(api.book, 'skills').mockRejectedValueOnce(new Error('x'))
    const { w } = await mountAt('/projects/p1/skills')
    expect(w.get('[data-test=skills-error]').text()).toContain('Повторити')
    await w.get('[data-test=skills-retry]').trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(2)
    expect(w.findAll('[data-test=skill-card]')).toHaveLength(2)
  })

  it('клік по картці відкриває шторку; «Показати на шляху» веде на /path?skill=', async () => {
    const { w, router } = await mountAt('/projects/p1/skills')
    await w.findAll('[data-test=skill-open]')[0].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.skillSheet).toBe('k1')
    const sheet = w.get('[data-test=skill-sheet]')
    expect(sheet.text()).toContain('Опис 1')
    expect(sheet.text()).toContain('2 теми')
    await w.get('[data-test=skill-show]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.path).toBe('/projects/p1/path')
    expect(router.currentRoute.value.query).toEqual({ skill: 'k1' })
  })

  it('тема у розгорнутій картці замінює skillSheet на topic', async () => {
    vi.spyOn(api.book, 'sphere').mockResolvedValue({
      sphere: sphere('s1', 'Перша'),
      units: [],
      prerequisites: [],
      dependents: [],
    })
    const { w, router } = await mountAt('/projects/p1/skills?skillSheet=k1')
    await w.get('[data-test=skill-sheet] [data-test=skill-topic]').trigger('click')
    await flushPromises()
    const q = router.currentRoute.value.query
    expect(q.topic).toBe('s1')
    expect(q.skillSheet).toBeUndefined()
  })
})

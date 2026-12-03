import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api } from '@/api/endpoints'
import type { Graph, Plan, Project, Report, Roadmap } from '@/api/types'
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
    profile: 'humanities',
    p_humanities: 0.25,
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
const graph: Graph = { tree: [], spheres: [], units: [], edges: [], associations: [] }
const roadmap: Roadmap = { run_id: 'r', goal: 'g', targets: [], stages: [] }
const report: Report = {
  funnel: {
    chunks: 120,
    pages: 340,
    prerequisite_candidates: 90,
    prerequisites: 60,
    spheres: 40,
    spheres_merged: 5,
    units: 200,
    units_rejected: 12,
  },
  by_section: [
    { node_id: 'c1', title: 'Вступ', spheres: 10, units: 50, links: 7, units_per_10_pages: 4.25 },
    { node_id: 'c2', title: 'Основи', spheres: 30, units: 150, links: 20, units_per_10_pages: 8 },
  ],
  unit_types: { definition: 120, fact: 60, mystery: 20 },
  cost_usd: 1.234,
  entities: null,
  warnings: ['Розділ «Вступ» має низьку густоту'],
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
  vi.spyOn(api.book, 'report').mockResolvedValue(report)
})
afterEach(() => {
  useProject().close()
  document.body.innerHTML = ''
})

describe('вкладка «Звіт»', () => {
  it('воронка, вартість і профіль', async () => {
    const { w } = await mountAt('/projects/p1/report')
    const steps = w.findAll('.rp-step').map((s) => s.text())
    expect(steps).toHaveLength(5)
    expect(steps[0]).toContain('340')
    expect(steps[2]).toContain('злито 5')
    expect(steps[3]).toContain('відкинуто 12')
    expect(steps[4]).toContain('з 90 кандидатів')
    expect(w.get('[data-test=report-cost]').text()).toBe('$1.23')
    expect(w.get('[data-test=report-meta]').text()).toContain(
      'профіль гуманітарний · гуманітарність 25%',
    )
  })

  it('таблиця за розділами, типи одиниць і попередження', async () => {
    const { w } = await mountAt('/projects/p1/report')
    const rows = w.findAll('[data-test=report-section]')
    expect(rows.map((r) => r.get('b').text())).toEqual(['Вступ', 'Основи'])
    expect(rows[0].text()).toContain('4.3')
    expect(w.findAll('[data-test=report-type]').map((t) => t.text())).toEqual([
      'Означення · 120',
      'Факти · 60',
      'mystery · 20',
    ])
    expect(w.get('[data-test=report-warnings]').text()).toContain('низьку густоту')
  })

  it('без попереджень — пояснення', async () => {
    vi.spyOn(api.book, 'report').mockResolvedValue({ ...report, warnings: [], by_section: [] })
    const { w } = await mountAt('/projects/p1/report')
    expect(w.get('[data-test=report-no-warnings]').text()).toContain('Попереджень немає')
    expect(w.find('[data-test=report-no-sections]').exists()).toBe(true)
  })

  it('помилка завантаження — «Повторити»', async () => {
    const spy = vi.spyOn(api.book, 'report').mockRejectedValueOnce(new Error('x'))
    const { w } = await mountAt('/projects/p1/report')
    await w.get('[data-test=report-retry]').trigger('click')
    await flushPromises()
    expect(spy).toHaveBeenCalledTimes(2)
    expect(w.find('[data-test=tab-report]').exists()).toBe(true)
  })
})

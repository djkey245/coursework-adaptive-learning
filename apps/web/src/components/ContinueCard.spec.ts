import { flushPromises, mount } from '@vue/test-utils'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Project, Roadmap } from '@/api/types'
import ContinueCard from './ContinueCard.vue'

function project(over: Partial<Project> = {}): Project {
  return {
    id: 'p1',
    title: 'Think Python',
    created_at: null,
    updated_at: null,
    plan: { goal: 'ціль', has_roadmap: true },
    book: {
      run_id: 'r1',
      profile: 'default',
      p_humanities: null,
      estimate: null,
      status: 'done',
      progress: {},
    },
    ...over,
  }
}

const stubs = { RouterLink: { props: ['to'], template: '<a :href="to"><slot /></a>' } }

describe('ContinueCard', () => {
  it('показує етап і час із роадмапу', async () => {
    const roadmap: Roadmap = {
      run_id: 'r1',
      goal: 'ціль',
      targets: [],
      total_minutes: 200,
      stages: [
        { index: 0, sphere_ids: ['a', 'b'], minutes: 60, title: 'Основи' },
        { index: 1, sphere_ids: ['c'], minutes: 140 },
      ],
    }
    vi.spyOn(api.plan, 'roadmap').mockResolvedValue(roadmap)
    const w = mount(ContinueCard, { props: { project: project() }, global: { stubs } })
    await flushPromises()
    expect(w.text()).toContain('Основи')
    expect(w.text()).toContain('3 теми')
    expect(w.text()).toContain('≈ 3 год 20 хв')
    expect(w.text()).toContain('Відкрити шлях')
  })

  it('пропускає відмічені теми: наступний етап — перший із невивченими', async () => {
    const roadmap: Roadmap = {
      run_id: 'r1',
      goal: 'ціль',
      targets: [],
      total_minutes: 140,
      stages: [
        {
          index: 0,
          sphere_ids: ['a', 'b'],
          minutes: 0,
          title: 'Основи',
          marks: { review: [], focus: [], known: ['a', 'b'] },
        },
        { index: 1, sphere_ids: ['c'], minutes: 140, title: 'Далі' },
      ],
    }
    vi.spyOn(api.plan, 'roadmap').mockResolvedValue(roadmap)
    const w = mount(ContinueCard, { props: { project: project() }, global: { stubs } })
    await flushPromises()
    expect(w.text()).toContain('Наступний етап: Далі')
    expect(w.text()).toContain('1 тема')
  })

  it('на 409 пропонує «Скласти шлях»', async () => {
    vi.spyOn(api.plan, 'roadmap').mockRejectedValue(
      new ApiError(409, 'plan_required', 'Спершу задайте ціль'),
    )
    const w = mount(ContinueCard, { props: { project: project() }, global: { stubs } })
    await flushPromises()
    expect(w.find('a').text()).toBe('Скласти шлях')
    expect(w.find('a').attributes('href')).toBe('/projects/p1')
  })
})

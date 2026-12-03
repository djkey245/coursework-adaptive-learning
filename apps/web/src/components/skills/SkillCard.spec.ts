import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import SkillCard from './SkillCard.vue'

const skill = {
  id: 'k1',
  ordinal: 1,
  name: 'Межі',
  description: 'Обчислювати границі',
  sphere_ids: ['s1', 's2'],
}
const topics = [
  { id: 's1', name: 'Перша', known: true },
  { id: 's2', name: 'Друга', known: false },
]

function card(progress: { skill_id: string; now: number; after: number } | null, expanded = false) {
  return mount(SkillCard, { props: { skill, progress, topics, expanded } })
}

describe('SkillCard', () => {
  it('показує дві смужки «Зараз» і «Після шляху» з відсотками', () => {
    const w = card({ skill_id: 'k1', now: 0.333, after: 0.8 })
    expect(w.text()).toContain('Межі')
    expect(w.text()).toContain('Обчислювати границі')
    const bars = w.get('[data-test=skill-bars]')
    expect(bars.text()).toContain('Зараз')
    expect(bars.text()).toContain('33%')
    expect(bars.text()).toContain('Після шляху')
    expect(bars.text()).toContain('80%')
    expect(w.findAll('.e-track')).toHaveLength(2)
    expect(w.findAll('.e-track > i')[1].attributes('style')).toContain('width: 80%')
  })

  it('без запису в roadmap.skills показує «Поза ціллю» замість смужок', () => {
    const w = card(null)
    expect(w.text()).toContain('Поза ціллю')
    expect(w.find('[data-test=skill-bars]').exists()).toBe(false)
  })

  it('› розгортає теми; відома тема позначена; клік по темі емітить open-topic', async () => {
    const w = card({ skill_id: 'k1', now: 0, after: 1 })
    expect(w.find('[data-test=skill-topics]').exists()).toBe(false)
    await w.get('[data-test=skill-toggle]').trigger('click')
    expect(w.emitted('toggle')).toHaveLength(1)
    await w.setProps({ expanded: true })
    const rows = w.findAll('[data-test=skill-topic]')
    expect(rows).toHaveLength(2)
    expect(rows[0].find('.known').exists()).toBe(true)
    expect(rows[1].find('.known').exists()).toBe(false)
    await rows[1].trigger('click')
    expect(w.emitted('topic')![0]).toEqual(['s2'])
  })

  it('клік по тілу картки емітить open', async () => {
    const w = card(null)
    await w.get('[data-test=skill-open]').trigger('click')
    expect(w.emitted('open')).toHaveLength(1)
  })
})

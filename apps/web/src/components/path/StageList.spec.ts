import { mount } from '@vue/test-utils'
import { describe, expect, it } from 'vitest'
import StageList from './StageList.vue'

describe('StageList: позначки тесту', () => {
  const props = {
    stages: [
      {
        index: 0,
        title: 'Етап',
        minutes: 60,
        ids: ['a', 'b', 'c'],
        marks: { review: ['a'], focus: ['b'] },
      },
    ],
    names: new Map([
      ['a', 'Перша'],
      ['b', 'Друга'],
      ['c', 'Третя'],
    ]),
    known: new Set<string>(),
    highlighted: new Set<string>(),
    currentId: null,
    selectedId: null,
  }

  it('«повторення» для marks.review і «слабке місце» для marks.focus', () => {
    const w = mount(StageList, { props })
    const topics = w.findAll('[data-test=topic]')
    expect(topics[0].get('[data-test=mark]').text()).toBe('повторення')
    expect(topics[1].get('[data-test=mark]').text()).toBe('слабке місце')
    expect(topics[2].find('[data-test=mark]').exists()).toBe(false)
  })

  it('без marks позначок немає', () => {
    const w = mount(StageList, {
      props: { ...props, stages: [{ ...props.stages[0], marks: undefined }] },
    })
    expect(w.find('[data-test=mark]').exists()).toBe(false)
  })

  it('знайома тема лишається у своєму етапі з позначкою «Знаю»', () => {
    const w = mount(StageList, { props: { ...props, known: new Set(['b']), currentStage: 0 } })
    const topics = w.findAll('[data-test=topic]')
    expect(topics).toHaveLength(3)
    expect(topics[1].classes()).toContain('known')
    expect(topics[1].text()).toContain('Знаю')
    expect(w.get('[data-test=stage-head]').text()).toContain('знайомих 1')
    expect(w.find('[data-test=stage-know]').exists()).toBe(true)
  })

  it('етап, де все знайоме, позначено галочкою без «Я знаю весь етап»', () => {
    const w = mount(StageList, {
      props: { ...props, known: new Set(['a', 'b', 'c']), currentStage: null },
    })
    expect(w.get('[data-test=stage]').classes()).toContain('done')
    expect(w.get('[data-test=stage-mark]').find('svg').exists()).toBe(true)
    expect(w.get('[data-test=stage-head]').text()).toContain('усе знайоме')
    expect(w.find('[data-test=stage-know]').exists()).toBe(false)
  })

  it('новий поточний етап розгортається', async () => {
    const two = {
      ...props,
      stages: [
        { index: 0, title: 'Перший', minutes: 10, ids: ['a'] },
        { index: 1, title: 'Другий', minutes: 10, ids: ['b'] },
      ],
      currentStage: 0,
    }
    const w = mount(StageList, { props: two })
    expect(w.findAll('[data-test=topic]')).toHaveLength(1)
    await w.setProps({ known: new Set(['a']), currentStage: 1 })
    expect(w.findAll('[data-test=topic]')).toHaveLength(2)
  })
})

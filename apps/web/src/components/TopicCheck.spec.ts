import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { api } from '@/api/endpoints'
import type { TopicCheck as Check } from '@/api/types'
import { useProject } from '@/stores/project'
import TopicCheck from './TopicCheck.vue'

function check(answered: boolean[], result: Check['result'] = null): Check {
  return {
    id: 'c1',
    sphere_id: 's1',
    questions: [0, 1].map((i) => ({
      id: `q${i}`,
      stem: `Питання ${i}?`,
      options: ['а', 'б', 'в', 'г'],
      choice: i < answered.length ? 1 : null,
      correct: i < answered.length ? answered[i] : null,
    })),
    result,
  }
}

beforeEach(() => {
  setActivePinia(createPinia())
  vi.restoreAllMocks()
  useProject().projectId = 'p1'
})

describe('TopicCheck', () => {
  it('питання по одному, вердикт зі сторінкою, висновок і «Я це вже знаю»', async () => {
    let release: (c: Check) => void = () => {}
    const start = vi
      .spyOn(api.check, 'start')
      .mockReturnValue(new Promise<Check>((r) => (release = r)))
    const answer = vi
      .spyOn(api.check, 'answer')
      .mockResolvedValueOnce({
        correct: true,
        quote: 'ц1',
        page_start: 4,
        page_end: 5,
        check: check([true]),
      })
      .mockResolvedValueOnce({
        correct: true,
        quote: 'ц2',
        page_start: 9,
        page_end: 9,
        check: check([true, true], { correct: 2, total: 2, verdict: 'known' }),
      })
    const known = vi.spyOn(api.plan, 'known').mockResolvedValue({ overrides: {} })
    const w = mount(TopicCheck, {
      props: { sphereId: 's1', topic: 'Тема', reading: 'с. 4–9' },
      global: { stubs: { teleport: true } },
    })

    await w.get('[data-test=check-start]').trigger('click')
    // Поки модель складає питання — прелоадер у модальному вікні.
    expect(w.find('[data-test=modal]').exists()).toBe(true)
    expect(w.get('[data-test=check-loading]').text()).toContain('Читаю с. 4–9')
    release(check([]))
    await flushPromises()
    expect(start).toHaveBeenCalledWith('p1', 's1')
    expect(w.text()).toContain('Питання 1 з 2')

    await w.findAll('[data-test=check-option]')[1].trigger('click')
    await flushPromises()
    expect(answer).toHaveBeenCalledWith('p1', 'c1', 'q0', 1)
    expect(w.get('[data-test=check-verdict]').text()).toContain('Правильно')
    expect(w.get('[data-test=check-verdict]').text()).toContain('с. 4–5')
    await w.get('[data-test=check-page]').trigger('click')
    expect(w.emitted('read')).toEqual([[4]])
    await w.get('[data-test=check-next]').trigger('click')
    expect(w.text()).toContain('Питання 2 з 2')

    await w.findAll('[data-test=check-option]')[1].trigger('click')
    await flushPromises()
    // Висновок — лише після «Підсумок», щоб учень дочитав останній вердикт.
    expect(w.find('[data-test=check-result]').exists()).toBe(false)
    await w.get('[data-test=check-next]').trigger('click')
    const res = w.get('[data-test=check-result]')
    expect(res.text()).toContain('2 з 2')
    expect(res.text()).toContain('Схоже, ви знаєте цю тему')

    await w.get('[data-test=check-known]').trigger('click')
    await flushPromises()
    expect(known).toHaveBeenCalledWith('p1', ['s1'], true)
  })

  it('слабке місце: без «Я це вже знаю», зі сторінками для читання', async () => {
    vi.spyOn(api.check, 'start').mockResolvedValue(check([]))
    vi.spyOn(api.check, 'answer')
      .mockResolvedValueOnce({
        correct: false,
        quote: 'ц',
        page_start: 4,
        page_end: 4,
        check: check([false]),
      })
      .mockResolvedValueOnce({
        correct: false,
        quote: 'ц',
        page_start: 4,
        page_end: 4,
        check: check([false, false], { correct: 0, total: 2, verdict: 'focus' }),
      })
    const w = mount(TopicCheck, {
      props: { sphereId: 's1', topic: 'Тема', reading: 'с. 4–9' },
      global: { stubs: { teleport: true } },
    })
    await w.get('[data-test=check-start]').trigger('click')
    await flushPromises()
    for (let i = 0; i < 2; i++) {
      await w.findAll('[data-test=check-option]')[0].trigger('click')
      await flushPromises()
      await w.get('[data-test=check-next]').trigger('click')
    }
    const res = w.get('[data-test=check-result]')
    expect(res.text()).toContain('Тут слабке місце')
    expect(w.find('[data-test=check-known]').exists()).toBe(false)
    await w.get('[data-test=check-read]').trigger('click')
    expect(w.emitted('read')).toEqual([[null]])

    await w.get('[data-test=check-close]').trigger('click')
    expect(w.find('[data-test=modal]').exists()).toBe(false)
  })

  it('відповідь попереднього запуску не потрапляє у знову відкрите вікно', async () => {
    const releases: ((c: Check) => void)[] = []
    vi.spyOn(api.check, 'start').mockImplementation(
      () => new Promise<Check>((r) => releases.push(r)),
    )
    const w = mount(TopicCheck, {
      props: { sphereId: 's1', topic: 'Тема', reading: 'с. 4–9' },
      global: { stubs: { teleport: true } },
    })
    await w.get('[data-test=check-start]').trigger('click')
    await w.get('[data-test=modal-close]').trigger('click')
    await w.get('[data-test=check-start]').trigger('click')

    releases[0]({ ...check([]), id: 'old' })
    await flushPromises()
    // Старий запит завершився, а новий ще ні — прелоадер лишається, питань немає.
    expect(w.find('[data-test=check-loading]').exists()).toBe(true)
    expect(w.find('[data-test=check-option]').exists()).toBe(false)

    releases[1](check([]))
    await flushPromises()
    expect(w.findAll('[data-test=check-option]')).toHaveLength(4)
  })
})

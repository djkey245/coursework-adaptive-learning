import { mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { useToast } from '@/stores/toast'
import Sheet from './Sheet.vue'
import Toast from './Toast.vue'

beforeEach(() => {
  setActivePinia(createPinia())
  vi.useFakeTimers()
})
afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('Toast', () => {
  it('«Скасувати» викликає callback і ховає тост', async () => {
    const run = vi.fn()
    const w = mount(Toast)
    useToast().show('Позначено як знайоме', { label: 'Скасувати', run })
    await w.vm.$nextTick()
    expect(w.get('[data-test=toast]').classes()).toContain('show')
    expect(w.text()).toContain('Позначено як знайоме')
    await w.get('[data-test=toast-action]').trigger('click')
    expect(run).toHaveBeenCalledOnce()
    expect(w.get('[data-test=toast]').classes()).not.toContain('show')
  })

  it('сам зникає за 6000 мс; новий тост замінює попередній', async () => {
    const w = mount(Toast)
    const t = useToast()
    t.show('перший')
    t.show('другий')
    await w.vm.$nextTick()
    expect(w.text()).toContain('другий')
    vi.advanceTimersByTime(5999)
    expect(t.current).not.toBeNull()
    vi.advanceTimersByTime(1)
    expect(t.current).toBeNull()
  })

  it('альбомна: поки відкрита бічна шторка, тост центрується ліворуч від неї', async () => {
    const w = mount(Toast)
    const sheet = mount(Sheet, { props: { label: 'Тема' } })
    await w.vm.$nextTick()
    expect(w.get('[data-test=toast]').classes()).toContain('beside-sheet')
    sheet.unmount()
    await w.vm.$nextTick()
    expect(w.get('[data-test=toast]').classes()).not.toContain('beside-sheet')
  })

  it('портрет: нижня шторка не зсуває тост убік', async () => {
    vi.stubGlobal('matchMedia', () => ({
      matches: true,
      addEventListener: () => {},
      removeEventListener: () => {},
    }))
    const w = mount(Toast)
    const sheet = mount(Sheet, { props: { label: 'Тема' } })
    await w.vm.$nextTick()
    expect(w.get('[data-test=toast]').classes()).not.toContain('beside-sheet')
    sheet.unmount()
  })
})

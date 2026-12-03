import { flushPromises, mount } from '@vue/test-utils'
import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createMemoryHistory } from 'vue-router'
import { api } from '@/api/endpoints'
import type { Graph, Plan, Project, Roadmap } from '@/api/types'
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
  overrides: { known: ['s2'] },
  quiz: null,
}
const sphere = (id: string, name: string, order: number, node: string | null) => ({
  id,
  name,
  description: '',
  book_order: order,
  doc_node_id: node,
  unit_count: 1,
})
const graph: Graph = {
  tree: [
    { id: 'c1', level: 1, page_start: 1, page_end: 5, parent_id: null, title: 'Розділ перший' },
    { id: 'c2', level: 1, page_start: 6, page_end: 9, parent_id: null, title: 'Розділ другий' },
  ],
  spheres: [
    sphere('s1', 'Алгоритми', 1, 'c1'),
    sphere('s2', 'Структури даних', 2, 'c1'),
    sphere('s3', 'Складність', 3, 'c2'),
    sphere('s4', 'Без розділу', 4, null),
  ],
  units: [],
  edges: [
    { src: 's1', dst: 's2', type: 'prerequisite', p: 1 },
    { src: 's2', dst: 's3', type: 'encompasses', p: null },
  ],
  associations: [{ src: 's1', dst: 's3', type: 'related_to' }],
}
const roadmap: Roadmap = {
  run_id: 'r',
  goal: 'g',
  targets: [],
  stages: [{ index: 0, sphere_ids: ['s1'], minutes: 30, title: 'Р' }],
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
})
afterEach(() => {
  useProject().close()
  document.body.innerHTML = ''
})

describe('вкладка «Карта книги»', () => {
  it('малює розділи й картки зі станами: знаю, у шляху, поза шляхом; «Інше» в кінці', async () => {
    const { w } = await mountAt('/projects/p1/map')
    expect(w.findAll('[data-test=map-section] b').map((b) => b.text())).toEqual([
      'Розділ перший',
      'Розділ другий',
      'Інше',
    ])
    const state = (id: string) =>
      w.get(`[data-test=map-card][data-id=${id}]`).attributes('data-state')
    expect(state('s1')).toBe('path')
    expect(state('s2')).toBe('known')
    expect(state('s3')).toBe('off')
    expect(w.findAll('[data-test=map-card]')).toHaveLength(4)
  })

  it('шари вимкнені: ребер немає; ввімкнення шару малює його ребра', async () => {
    const { w } = await mountAt('/projects/p1/map')
    expect(w.findAll('[data-test=map-edge]')).toHaveLength(0)
    await w.get('[data-test=layer-prerequisite]').trigger('click')
    expect(w.get('[data-test=layer-prerequisite]').attributes('aria-pressed')).toBe('true')
    expect(w.findAll('[data-test=map-edge]')).toHaveLength(1)
    await w.get('[data-test=layer-association]').trigger('click')
    expect(w.findAll('[data-test=map-edge]')).toHaveLength(2)
    await w.get('[data-test=layer-prerequisite]').trigger('click')
    expect(w.findAll('[data-test=map-edge]')).toHaveLength(1)
  })

  it('тап по картці відкриває ?topic= і лишає лише інцидентні ребра', async () => {
    const { w, router } = await mountAt('/projects/p1/map')
    await w.get('[data-test=map-card][data-id=s2]').trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.topic).toBe('s2')
    const edges = w.findAll('[data-test=map-edge]')
    expect(edges).toHaveLength(2)
    expect(edges.every((e) => e.attributes('opacity') === '1')).toBe(true)
    expect(w.get('[data-test=map-card][data-id=s2]').classes()).toContain('focus')
  })

  it('пошук підсвічує збіги й веде до теми', async () => {
    const { w, router } = await mountAt('/projects/p1/map')
    await w.get('[data-test=map-search]').setValue('струк')
    const results = w.findAll('[data-test=map-result]')
    expect(results).toHaveLength(1)
    expect(results[0].text()).toContain('Структури даних')
    expect(w.get('[data-test=map-board]').classes()).toContain('searching')
    expect(w.get('[data-test=map-card][data-id=s2]').classes()).toContain('match')
    expect(w.get('[data-test=map-card][data-id=s1]').classes()).not.toContain('match')
    await results[0].trigger('click')
    await flushPromises()
    expect(router.currentRoute.value.query.topic).toBe('s2')
    expect(w.find('[data-test=map-results]').exists()).toBe(false)
  })

  it('пошук без збігів — підказка', async () => {
    const { w } = await mountAt('/projects/p1/map')
    await w.get('[data-test=map-search]').setValue('нема такого')
    expect(w.get('[data-test=map-results]').text()).toContain('Нічого не знайдено')
  })

  it('кнопки масштабу міняють перетворення дошки', async () => {
    const { w } = await mountAt('/projects/p1/map')
    const before = w.get('[data-test=map-board]').attributes('style')
    await w.get('[data-test=zoom-in]').trigger('click')
    const zoomed = w.get('[data-test=map-board]').attributes('style')
    expect(zoomed).not.toBe(before)
    await w.get('[data-test=zoom-fit]').trigger('click')
    expect(w.get('[data-test=map-board]').attributes('style')).toBe(before)
  })

  it('колесо масштабує дошку', async () => {
    const { w } = await mountAt('/projects/p1/map')
    const before = w.get('[data-test=map-board]').attributes('style')
    await w.get('[data-test=map-view]').trigger('wheel', { deltaY: -200 })
    expect(w.get('[data-test=map-board]').attributes('style')).not.toBe(before)
  })

  it('роадмап без цілі (null) не блокує карту', async () => {
    vi.spyOn(api.plan, 'roadmap').mockRejectedValue(new Error('x'))
    const { w } = await mountAt('/projects/p1/map')
    expect(w.findAll('[data-test=map-card]')).toHaveLength(4)
    expect(w.get('[data-test=map-card][data-id=s1]').attributes('data-state')).toBe('off')
  })

  it('порожній граф — пояснення', async () => {
    vi.spyOn(api.book, 'graph').mockResolvedValue({ ...graph, tree: [], spheres: [] })
    const { w } = await mountAt('/projects/p1/map')
    expect(w.get('[data-test=map-empty]').text()).toContain('На карті поки нічого немає')
  })

  it('помилка завантаження — «Повторити»', async () => {
    // Граф запитують і ProjectView, і вкладка: збій має бути в обох.
    const spy = vi.spyOn(api.book, 'graph').mockRejectedValue(new Error('x'))
    const { w } = await mountAt('/projects/p1/map')
    expect(w.get('[data-test=map-error]').text()).toContain('Повторити')
    spy.mockResolvedValue(graph)
    await w.get('[data-test=map-retry]').trigger('click')
    await flushPromises()
    expect(w.findAll('[data-test=map-card]')).toHaveLength(4)
  })

  describe('шторка теми не перебудовує карту', () => {
    // Вікно вузьчає на ширину падінгу `.pv-main` (так працює шторка в альбомній орієнтації).
    let pad = 0
    let FULL = 1100
    let roCallback: (() => void) | null = null
    const origWidth = Object.getOwnPropertyDescriptor(HTMLElement.prototype, 'clientWidth')

    beforeEach(() => {
      pad = 0
      FULL = 1100
      Object.defineProperty(HTMLElement.prototype, 'clientWidth', {
        configurable: true,
        get() {
          return (this as HTMLElement).classList.contains('mp-view') ? FULL - pad : 0
        },
      })
      vi.stubGlobal(
        'ResizeObserver',
        class {
          constructor(cb: () => void) {
            roCallback = cb
          }
          observe() {}
          disconnect() {}
        },
      )
    })
    afterEach(() => {
      vi.unstubAllGlobals()
      if (origWidth) Object.defineProperty(HTMLElement.prototype, 'clientWidth', origWidth)
    })

    async function resizeTo(newPad: number) {
      pad = newPad
      ;(document.querySelector('.pv-main') as HTMLElement).style.paddingRight = `${newPad}px`
      roCallback!()
      await flushPromises()
    }
    const boardStyle = (w: {
      get: (s: string) => { attributes: (n: string) => string | undefined }
    }) => w.get('[data-test=map-board]').attributes('style')

    it('відкриття, закриття й проміжні ширини анімації не міняють розкладку й масштаб', async () => {
      const { w } = await mountAt('/projects/p1/map')
      const before = boardStyle(w)
      await w.get('[data-test=map-card][data-id=s2]').trigger('click')
      await flushPromises()
      for (const p of [100, 250, 444]) {
        await resizeTo(p)
        expect(boardStyle(w)).toBe(before)
      }
      // закриття: падінг повертається 444 → 0 через проміжні кроки
      const query = { ...w.vm.$route.query }
      delete query.topic
      await w.vm.$router.replace({ query })
      await flushPromises()
      expect(boardStyle(w)).toBe(before)
      for (const p of [300, 120, 0]) {
        await resizeTo(p)
        expect(boardStyle(w)).toBe(before)
      }
    })

    it('глибоке посилання з ?topic при вузькому вікні дає ту саму розкладку, що й без шторки', async () => {
      FULL = 1500 // 4 колонки: відрізняється від стартових за замовчуванням
      const plain = await mountAt('/projects/p1/map')
      const reference = boardStyle(plain.w)
      plain.w.unmount()
      document.body.innerHTML = ''
      useProject().close()
      pad = 444
      // падінг уже на місці до першого вимірювання
      const origGet = window.getComputedStyle.bind(window)
      vi.spyOn(window, 'getComputedStyle').mockImplementation((el, pseudo) => {
        const cs = origGet(el, pseudo)
        return el.classList.contains('pv-main')
          ? ({ ...cs, paddingRight: '444px' } as CSSStyleDeclaration)
          : cs
      })
      const { w } = await mountAt('/projects/p1/map?topic=s2')
      const widthOf = (st: string | undefined) => /width: ([\d.]+)px/.exec(st ?? '')?.[1]
      expect(widthOf(boardStyle(w))).toBe(widthOf(reference))
    })

    it('вибір у пошуку: focusOn враховує місце під шторку й переживає звуження', async () => {
      const parse = (st: string | undefined) => {
        const m = /translate\(([-\d.]+)px,\s*([-\d.]+)px\) scale\(([-\d.]+)\)/.exec(st ?? '')!
        return { x: Number(m[1]), y: Number(m[2]), k: Number(m[3]) }
      }
      // Опорний запуск: портрет (резерву немає) — з нього виводимо центр картки.
      vi.stubGlobal('matchMedia', () => ({
        matches: true,
        addEventListener: () => {},
        removeEventListener: () => {},
      }))
      const ref = await mountAt('/projects/p1/map')
      await ref.w.get('[data-test=map-search]').setValue('складн')
      await ref.w.get('[data-test=map-result]').trigger('click')
      await flushPromises()
      const r = parse(boardStyle(ref.w))
      const cx = (FULL / 2 - r.x) / r.k
      ref.w.unmount()
      document.body.innerHTML = ''
      useProject().close()
      vi.unstubAllGlobals()
      vi.stubGlobal(
        'ResizeObserver',
        class {
          constructor(cb: () => void) {
            roCallback = cb
          }
          observe() {}
          disconnect() {}
        },
      )

      const { w } = await mountAt('/projects/p1/map')
      await w.get('[data-test=map-search]').setValue('складн')
      await w.get('[data-test=map-result]').trigger('click')
      await flushPromises()
      const got = parse(boardStyle(w))
      // Очікуване: те саме перетворення, але для ширини без 444 px під шторку.
      const vw = FULL - 444
      const k = Math.max(0.25, Math.min(1.2, vw / (196 + 520 + 48), (768 - 90) / (40 + 400 + 48)))
      expect(got.k).toBeCloseTo(k, 5)
      expect(got.x).toBeCloseTo(vw / 2 - k * cx, 3)
      expect(got.k).not.toBeCloseTo(r.k, 3)
      await resizeTo(444)
      expect(parse(boardStyle(w))).toEqual(got)
    })
  })
})

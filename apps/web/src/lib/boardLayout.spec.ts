import { describe, expect, it } from 'vitest'
import type { Graph, SphereOut, TreeNode } from '@/api/types'
import {
  OTHER_ID,
  clipToCard,
  columnCount,
  edgeLanes,
  edgePath,
  edgesFor,
  fitTransform,
  layoutBoard,
  pillGeometry,
  sections,
  zoomAround,
  zoomToRect,
  type BoardEdge,
  type Layer,
} from './boardLayout'

const node = (id: string, level: number, parent: string | null, title = id): TreeNode => ({
  id,
  level,
  page_start: 1,
  page_end: 2,
  parent_id: parent,
  title,
})
const sphere = (id: string, order: number, node_id: string | null, name = id): SphereOut => ({
  id,
  name,
  description: '',
  book_order: order,
  doc_node_id: node_id,
  unit_count: 1,
})
const graph = (over: Partial<Graph> = {}): Graph => ({
  tree: [],
  spheres: [],
  units: [],
  edges: [],
  associations: [],
  ...over,
})

describe('sections', () => {
  it('групує сфери за предком першого рівня й сортує за book_order', () => {
    const g = graph({
      tree: [node('c1', 1, null), node('c1a', 2, 'c1'), node('c2', 1, null)],
      spheres: [
        sphere('b', 3, 'c1a'),
        sphere('a', 1, 'c1'),
        sphere('c', 2, 'c2'),
        sphere('d', 0, 'c1a'),
      ],
    })
    const out = sections(g)
    expect(out.map((s) => s.node.id)).toEqual(['c1', 'c2'])
    expect(out[0].spheres.map((s) => s.id)).toEqual(['d', 'a', 'b'])
    expect(out[1].spheres.map((s) => s.id)).toEqual(['c'])
  })

  it('реальний граф: корінь level 0, розділи — level 1, підрозділи глибше', () => {
    const g = graph({
      tree: [
        node('root', 0, null, 'Книга'),
        node('c1', 1, 'root'),
        node('c1a', 2, 'c1'),
        node('c1b', 3, 'c1a'),
        node('c2', 1, 'root'),
        node('c2a', 2, 'c2'),
      ],
      spheres: [
        sphere('a', 1, 'c1b'),
        sphere('b', 2, 'c2a'),
        sphere('c', 3, 'c1'),
        sphere('r', 4, 'root'),
      ],
    })
    const out = sections(g)
    expect(out.map((s) => s.node.id)).toEqual(['c1', 'c2', OTHER_ID])
    expect(out[0].spheres.map((s) => s.id)).toEqual(['a', 'c'])
    expect(out[1].spheres.map((s) => s.id)).toEqual(['b'])
    expect(out[2].spheres.map((s) => s.id)).toEqual(['r'])
  })

  it('без вузлів level 1 розділ — мінімальний level (пласке дерево)', () => {
    const g = graph({
      tree: [node('p', 2, null), node('q', 2, null), node('x', 3, 'p')],
      spheres: [sphere('a', 1, 'x'), sphere('b', 2, 'q')],
    })
    expect(sections(g).map((s) => s.node.id)).toEqual(['p', 'q'])
  })

  it('сфера без doc_node_id чи з невідомим вузлом іде в «Інше» в кінці', () => {
    const g = graph({
      tree: [node('c1', 1, null)],
      spheres: [sphere('a', 1, null), sphere('b', 2, 'c1'), sphere('c', 3, 'ghost')],
    })
    const out = sections(g)
    expect(out.map((s) => s.node.id)).toEqual(['c1', OTHER_ID])
    expect(out[1].node.title).toBe('Інше')
    expect(out[1].spheres.map((s) => s.id)).toEqual(['a', 'c'])
  })

  it('порожні розділи не повертаються; без дерева все — «Інше»', () => {
    const g = graph({
      tree: [node('c1', 1, null), node('c2', 1, null)],
      spheres: [sphere('a', 1, 'c2')],
    })
    expect(sections(g).map((s) => s.node.id)).toEqual(['c2'])
    expect(sections(graph({ spheres: [sphere('a', 1, null)] })).map((s) => s.node.id)).toEqual([
      OTHER_ID,
    ])
    expect(sections(graph())).toEqual([])
  })

  it('цикл у parent_id не зависає', () => {
    const g = graph({
      tree: [node('x', 2, 'y'), node('y', 2, 'x'), node('c', 1, null)],
      spheres: [sphere('a', 1, 'x')],
    })
    expect(sections(g).map((s) => s.node.id)).toEqual([OTHER_ID])
  })
})

describe('edgesFor', () => {
  const g = graph({
    edges: [
      { src: 'a', dst: 'b', type: 'prerequisite', p: 0.9 },
      { src: 'b', dst: 'c', type: 'encompasses', p: null },
      { src: 'x', dst: 'y', type: 'weird', p: null },
    ],
    associations: [{ src: 'a', dst: 'c', type: 'related_to' }],
  })

  it('з вимкненими шарами й без фокуса — порожньо', () => {
    expect(edgesFor(g, new Set())).toEqual([])
  })

  it('повертає ребра лише ввімкнених шарів; асоціації — з graph.associations', () => {
    const layers = new Set<Layer>(['association'])
    expect(edgesFor(g, layers)).toEqual([{ src: 'a', dst: 'c', kind: 'association' }])
    expect(edgesFor(g, new Set<Layer>(['prerequisite', 'encompasses'])).map((e) => e.kind)).toEqual(
      ['prerequisite', 'encompasses'],
    )
  })

  it('з focus — лише інцидентні, незалежно від шарів', () => {
    const out = edgesFor(g, new Set(), 'c')
    expect(out.map((e) => `${e.src}>${e.dst}:${e.kind}`)).toEqual([
      'b>c:encompasses',
      'a>c:association',
    ])
  })

  it('невідомі типи ребер ігноруються', () => {
    expect(edgesFor(g, new Set(), 'x')).toEqual([])
  })
})

describe('layoutBoard', () => {
  const mk = (n: number, name = 'Тема') =>
    Array.from({ length: n }, (_, i) => sphere(`s${i}`, i, null, name))
  const secs = (counts: number[]) =>
    counts.map((n, i) => ({
      node: node(`c${i}`, 1, null),
      spheres: mk(n).map((s) => ({ ...s, id: `c${i}-${s.id}` })),
    }))

  it('геометрія пілюль: довгі назви — одна колонка 400, короткі — дві по 196', () => {
    expect(pillGeometry(mk(3, 'x'.repeat(30)))).toEqual({ pcol: 1, pw: 400 })
    expect(pillGeometry(mk(3, 'коротка'))).toEqual({ pcol: 2, pw: 196 })
    expect(pillGeometry([])).toEqual({ pcol: 2, pw: 196 })
  })

  it('кількість колонок за шириною: 2…4', () => {
    expect(columnCount(0)).toBe(2)
    expect(columnCount(900)).toBe(2)
    expect(columnCount(1100)).toBe(3)
    expect(columnCount(5000)).toBe(4)
  })

  it('розкладає розділи в найнижчу колонку, позиції детерміновані', () => {
    const a = layoutBoard(secs([4, 2, 2]), { cols: 2, pcol: 2, pw: 196 })
    const b = layoutBoard(secs([4, 2, 2]), { cols: 2, pcol: 2, pw: 196 })
    expect(a).toEqual(b)
    // SW = 196*2 + 8 + 32 = 432; розділ 0 — колонка 0, розділ 1 — колонка 1
    expect(a.secs[0]).toMatchObject({ x: 0, y: 0, w: 432 })
    expect(a.secs[1]).toMatchObject({ x: 432 + 40, y: 0 })
    // h0 = 56 + 2*(40+8) - 8 + 16 = 160; h1 = 56 + 1*48 - 8 + 16 = 112 → розділ 2 під розділом 1
    expect(a.secs[0].h).toBe(160)
    expect(a.secs[1].h).toBe(112)
    expect(a.secs[2]).toMatchObject({ x: 472, y: 112 + 40 })
    expect(a.pos.get('c0-s0')).toEqual({ x: 16, y: 56 })
    expect(a.pos.get('c0-s1')).toEqual({ x: 16 + 196 + 8, y: 56 })
    expect(a.pos.get('c0-s2')).toEqual({ x: 16, y: 56 + 48 })
    expect(a.W).toBe(2 * 432 + 40)
    expect(a.H).toBe(Math.max(160, 112 + 40 + 112))
  })

  it('порожній вхід — нульовий розмір', () => {
    expect(layoutBoard([], { cols: 2, pcol: 2, pw: 196 })).toMatchObject({ W: 0, H: 0 })
  })
})

describe('геометрія ребер', () => {
  it('clipToCard: точка на межі картки в напрямку цілі', () => {
    const p = clipToCard({ x: 0, y: 0 }, [500, 20], 100, 40)
    expect(p[0]).toBeCloseTo(103)
    expect(p[1]).toBeCloseTo(20)
    expect(clipToCard({ x: 0, y: 0 }, [50, 20], 100, 40)).toEqual([50, 20])
  })

  it('edgePath: квадратична крива між межами карток', () => {
    const d = edgePath({ x: 0, y: 0 }, { x: 300, y: 0 }, 100, 40)
    expect(d).toMatch(/^M[\d.-]+,[\d.-]+ Q[\d.-]+,[\d.-]+ [\d.-]+,[\d.-]+$/)
    const [, mx] = /Q([\d.-]+),/.exec(d)!
    expect(Number(mx)).toBeGreaterThan(150)
  })
})

/** Числа шляху SVG: [x0, y0, ...контрольні, xEnd, yEnd]. */
const nums = (d: string) => d.match(/-?[\d.]+/g)!.map(Number)

describe('ребра між тією самою парою й сусідніми картками', () => {
  const far = [{ x: 0, y: 0 }, { x: 400, y: 200 }] as const

  it('edgeLanes: кожне ребро пари (у будь-якому напрямку) має свою доріжку', () => {
    const edges: BoardEdge[] = [
      { src: 'a', dst: 'b', kind: 'prerequisite' },
      { src: 'b', dst: 'a', kind: 'encompasses' },
      { src: 'c', dst: 'd', kind: 'prerequisite' },
      { src: 'a', dst: 'b', kind: 'encompasses' },
    ]
    expect(edgeLanes(edges)).toEqual([0, 1, 0, 2])
  })

  it('зустрічні й співнапрямлені ребра різних доріжок розходяться разом зі стрілками', () => {
    const ab0 = nums(edgePath(far[0], far[1], 196, 40, 0))
    const ab1 = nums(edgePath(far[0], far[1], 196, 40, 1))
    const ba1 = nums(edgePath(far[1], far[0], 196, 40, 1))
    // Співнапрямлені ребра (наприклад, передумова й «охоплює») вигинаються в різні боки й входять у різні точки.
    expect(ab1.slice(0, 2)).not.toEqual(ab0.slice(0, 2))
    expect(ab1.slice(2, 4)).not.toEqual(ab0.slice(2, 4))
    expect(ab1.slice(4, 6)).not.toEqual(ab0.slice(4, 6))
    // Зустрічні ребра з доріжками від edgeLanes теж вигинаються в різні боки (не перекриваються).
    expect(ba1.slice(2, 4)).not.toEqual(ab0.slice(2, 4))
  })

  it('сусіди в колонці: петля збоку, кінцевий відрізок довгий, стрілку видно', () => {
    const d = edgePath({ x: 0, y: 0 }, { x: 0, y: 48 }, 196, 40)
    expect(d.startsWith('M')).toBe(true)
    expect(d).toContain(' C')
    const n = nums(d)
    const [x0, y0, , , c2x, c2y, x1, y1] = n
    expect(x0).toBeGreaterThan(196) // з правого боку картки
    expect(x1).toBeGreaterThan(196)
    expect(Math.hypot(c2x - x1, c2y - y1)).toBeGreaterThanOrEqual(24)
    // Друга доріжка — з іншого боку.
    expect(nums(edgePath({ x: 0, y: 0 }, { x: 0, y: 48 }, 196, 40, 1))[0]).toBeLessThan(0)
    // Третя доріжка — з того ж боку, що й перша, але ширший виліт і зсунуті кінці.
    const n2 = nums(edgePath({ x: 0, y: 0 }, { x: 0, y: 48 }, 196, 40, 2))
    expect(n2[0]).toBeGreaterThan(196)
    expect(n2[2]).toBeGreaterThan(n[2])
    expect(n2[1]).not.toBe(y0)
    expect(n2[7]).not.toBe(y1)
  })

  it('сусіди в рядку: петля згори, третя доріжка ширша зі зсунутими кінцями', () => {
    const n0 = nums(edgePath({ x: 0, y: 0 }, { x: 204, y: 0 }, 196, 40))
    expect(n0[1]).toBeLessThan(0)
    expect(n0[n0.length - 1]).toBeLessThan(0)
    const n2 = nums(edgePath({ x: 0, y: 0 }, { x: 204, y: 0 }, 196, 40, 2))
    expect(n2[3]).toBeLessThan(n0[3])
    expect(n2[0]).not.toBe(n0[0])
    expect(n2[6]).not.toBe(n0[6])
  })
})

describe('перетворення вигляду', () => {
  it('fitTransform вписує ширину й не збільшує понад 1', () => {
    expect(fitTransform(1048, 2000)).toEqual({ k: 0.5, x: 24, y: 88 })
    const t = fitTransform(500, 400)
    expect(t.k).toBe(1)
    expect(t.x).toBe(50)
  })

  it('zoomAround тримає точку під курсором і обмежує масштаб 0.25–2', () => {
    const t = zoomAround({ k: 1, x: 0, y: 0 }, 2, 100, 50)
    expect(t).toEqual({ k: 2, x: -100, y: -50 })
    expect(zoomAround({ k: 1.9, x: 0, y: 0 }, 5, 0, 0).k).toBe(2)
    expect(zoomAround({ k: 0.3, x: 0, y: 0 }, 0.1, 0, 0).k).toBe(0.25)
  })

  it('zoomToRect центрує прямокутник', () => {
    const t = zoomToRect({ x: 100, y: 100, w: 200, h: 100 }, 1000, 600)
    expect(t.k).toBeLessThanOrEqual(1.2)
    // центр прямокутника проєктується в центр вікна
    expect(t.x + t.k * 200).toBeCloseTo(500)
  })
})

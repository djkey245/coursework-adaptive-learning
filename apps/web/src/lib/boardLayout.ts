/** Чиста геометрія карти книги: розділи, розкладка карток, ребра, перетворення вигляду (без DOM). */
import type { Graph, SphereOut, TreeNode } from '@/api/types'

export type Layer = 'prerequisite' | 'encompasses' | 'association'
export interface BoardEdge {
  src: string
  dst: string
  kind: Layer
}
export interface Section {
  node: TreeNode
  spheres: SphereOut[]
}

/** Службовий розділ для сфер без вузла змісту. */
export const OTHER_ID = '__other'

/**
 * Розділи — вузли `level === 1` (як у звіті: корінь `level 0` — сама книга); сфера належить
 * розділу за ланцюжком `parent_id`. Без жодного вузла `level 1` — мінімальний `level` (пласке дерево).
 */
export function sections(graph: Graph): Section[] {
  const nodes = new Map(graph.tree.map((n) => [n.id, n]))
  const top = graph.tree.some((n) => n.level === 1)
    ? 1
    : graph.tree.length
      ? Math.min(...graph.tree.map((n) => n.level))
      : 0

  function sectionOf(sphere: SphereOut): string {
    const seen = new Set<string>()
    let cur = sphere.doc_node_id ? nodes.get(sphere.doc_node_id) : undefined
    while (cur && !seen.has(cur.id)) {
      if (cur.level === top) return cur.id
      seen.add(cur.id)
      cur = cur.parent_id ? nodes.get(cur.parent_id) : undefined
    }
    return OTHER_ID
  }

  const bySection = new Map<string, SphereOut[]>()
  for (const s of [...graph.spheres].sort((a, b) => a.book_order - b.book_order)) {
    const key = sectionOf(s)
    const list = bySection.get(key)
    if (list) list.push(s)
    else bySection.set(key, [s])
  }

  const out: Section[] = graph.tree
    .filter((n) => n.level === top && bySection.has(n.id))
    .map((n) => ({ node: n, spheres: bySection.get(n.id)! }))
  const other = bySection.get(OTHER_ID)
  if (other) {
    out.push({
      node: {
        id: OTHER_ID,
        level: top,
        page_start: 0,
        page_end: 0,
        parent_id: null,
        title: 'Інше',
      },
      spheres: other,
    })
  }
  return out
}

/** Ребра ввімкнених шарів; з `focus` — лише інцидентні (шари тоді не потрібні). */
export function edgesFor(graph: Graph, layers: Set<Layer>, focus?: string | null): BoardEdge[] {
  const all: BoardEdge[] = []
  for (const e of graph.edges) {
    if (e.type === 'prerequisite' || e.type === 'encompasses') {
      all.push({ src: e.src, dst: e.dst, kind: e.type })
    }
  }
  for (const a of graph.associations) all.push({ src: a.src, dst: a.dst, kind: 'association' })
  if (focus) return all.filter((e) => e.src === focus || e.dst === focus)
  return all.filter((e) => layers.has(e.kind))
}

// ── Розкладка ──────────────────────────────────────────────────────────────

export const PG = 8
export const PAD = 16
export const HEAD = 56
export const GAP = 40
export const PH = 40

export interface Point {
  x: number
  y: number
}
export interface PlacedSection {
  node: TreeNode
  spheres: SphereOut[]
  x: number
  y: number
  w: number
  h: number
}
export interface BoardLayout {
  pos: Map<string, Point>
  secs: PlacedSection[]
  W: number
  H: number
}

/** Довгі назви (гуманітарні книги) — одна колонка тем у розділі, короткі — дві. */
export function pillGeometry(spheres: SphereOut[]): { pcol: number; pw: number } {
  const mean = spheres.length ? spheres.reduce((a, s) => a + s.name.length, 0) / spheres.length : 0
  return mean > 26 ? { pcol: 1, pw: 400 } : { pcol: 2, pw: 196 }
}

/** Кількість колонок розділів за шириною вікна: 2…4. */
export function columnCount(width: number): number {
  return Math.max(2, Math.min(4, Math.floor((width - 40) / 480) + 1))
}

/** Масонрі розділів: кожен наступний іде в найнижчу колонку. */
export function layoutBoard(
  secs: Section[],
  opts: { cols: number; pcol: number; pw: number },
): BoardLayout {
  const { cols, pcol, pw } = opts
  const sw = pw * pcol + PG * (pcol - 1) + PAD * 2
  const colY: number[] = Array(cols).fill(0)
  const pos = new Map<string, Point>()
  const placed: PlacedSection[] = []
  for (const s of secs) {
    const rows = Math.ceil(s.spheres.length / pcol)
    const h = HEAD + rows * (PH + PG) - PG + PAD
    const k = colY.indexOf(Math.min(...colY))
    const x = k * (sw + GAP)
    const y = colY[k]
    colY[k] += h + GAP
    placed.push({ ...s, x, y, w: sw, h })
    s.spheres.forEach((sp, j) => {
      pos.set(sp.id, {
        x: x + PAD + (j % pcol) * (pw + PG),
        y: y + HEAD + Math.floor(j / pcol) * (PH + PG),
      })
    })
  }
  return {
    pos,
    secs: placed,
    W: placed.length ? cols * sw + (cols - 1) * GAP : 0,
    H: placed.length ? Math.max(...colY) - GAP : 0,
  }
}

// ── Ребра ──────────────────────────────────────────────────────────────────

/** Точка на межі картки `card` у напрямку `from` (з відступом 3 px, щоб було видно стрілку). */
export function clipToCard(
  card: Point,
  from: [number, number],
  pw: number,
  ph = PH,
): [number, number] {
  const cx = card.x + pw / 2
  const cy = card.y + ph / 2
  const dx = from[0] - cx
  const dy = from[1] - cy
  if (!dx && !dy) return [cx, cy]
  const t = Math.min(Math.abs((pw / 2 + 3) / (dx || 1e-9)), Math.abs((ph / 2 + 3) / (dy || 1e-9)))
  return [cx + dx * t, cy + dy * t]
}

/** Сусідні картки ближче за стільки (зазор між краями) з'єднуються петлею, а не прямою. */
export const NEAR_GAP = 40
/** Виліт петлі від краю картки: кінцевий відрізок такої довжини — стрілку видно. */
const LOOP = 34
/** Додатковий вигин чи виліт для кожної наступної доріжки тієї самої пари карток. */
const LANE_STEP = 24

/**
 * Номер доріжки кожного ребра: ребра між тією самою парою карток (у будь-якому напрямку,
 * будь-якого шару) отримують 0, 1, 2… — щоб передумова й «охоплює» не лягали одна на одну.
 */
export function edgeLanes(edges: Pick<BoardEdge, 'src' | 'dst'>[]): number[] {
  const seen = new Map<string, number>()
  return edges.map((e) => {
    const key = e.src < e.dst ? `${e.src}|${e.dst}` : `${e.dst}|${e.src}`
    const lane = seen.get(key) ?? 0
    seen.set(key, lane + 1)
    return lane
  })
}

const f = (n: number) => Math.round(n * 10) / 10

/**
 * Шлях ребра між картками. Далекі картки — квадратична крива з вигином, перпендикулярним до
 * осі пари карток: парні й непарні доріжки вигинаються в різні боки й входять у різні точки
 * межі картки, тож і зустрічні, і співнапрямлені ребра та їхні стрілки не накладаються.
 * Сусідні картки (зазор < NEAR_GAP) — петля: виходить збоку (картки в колонці) чи згори (у рядку)
 * і входить у ціль з того самого боку, тож стрілка має видиму довжину.
 */
export function edgePath(src: Point, dst: Point, pw: number, ph = PH, lane = 0): string {
  const sc: [number, number] = [src.x + pw / 2, src.y + ph / 2]
  const dc: [number, number] = [dst.x + pw / 2, dst.y + ph / 2]
  const dx = dc[0] - sc[0]
  const dy = dc[1] - sc[1]
  const gapX = Math.max(0, Math.abs(dx) - pw)
  const gapY = Math.max(0, Math.abs(dy) - ph)
  const side = lane % 2 === 0 ? 1 : -1
  const step = Math.floor(lane / 2)

  if (Math.max(gapX, gapY) < NEAR_GAP) {
    // Парні доріжки — з одного боку, непарні — з протилежного; далі виліт і зсув кінців більшають.
    const reach = LOOP + step * LANE_STEP
    if (Math.abs(dx) < pw) {
      const shift = step * 8
      const sy = sc[1] + (dy >= 0 ? -shift : shift)
      const ey = dc[1] + (dy >= 0 ? shift : -shift)
      const ax = sc[0] + side * (pw / 2 + 3)
      const bx = dc[0] + side * (pw / 2 + 3)
      const cx = Math.max(ax * side, bx * side) * side + side * reach
      return `M${f(ax)},${f(sy)} C${f(cx)},${f(sy)} ${f(cx)},${f(ey)} ${f(bx)},${f(ey)}`
    }
    const shift = step * 16
    const sx = sc[0] + (dx >= 0 ? -shift : shift)
    const ex = dc[0] + (dx >= 0 ? shift : -shift)
    const ay = sc[1] - side * (ph / 2 + 3)
    const by = dc[1] - side * (ph / 2 + 3)
    const cy = Math.min(ay * side, by * side) * side - side * reach
    return `M${f(sx)},${f(ay)} C${f(sx)},${f(cy)} ${f(ex)},${f(cy)} ${f(ex)},${f(by)}`
  }

  const dist = Math.hypot(dx, dy) || 1
  // Канонічна нормаль не залежить від напрямку ребра, тож різні доріжки завжди розходяться.
  const canon = src.x < dst.x || (src.x === dst.x && src.y < dst.y) ? 1 : -1
  const nx = (canon * -dy) / dist
  const ny = (canon * dx) / dist
  const bend = side * (Math.max(28, dist * 0.14) + step * 32)
  const mx = (sc[0] + dc[0]) / 2 + nx * bend
  const my = (sc[1] + dc[1]) / 2 + ny * bend
  const a = clipToCard(src, [mx, my], pw, ph)
  const b = clipToCard(dst, [mx, my], pw, ph)
  return `M${f(a[0])},${f(a[1])} Q${f(mx)},${f(my)} ${f(b[0])},${f(b[1])}`
}

// ── Масштаб і панорамування ────────────────────────────────────────────────

export interface Transform {
  k: number
  x: number
  y: number
}
export const MIN_SCALE = 0.25
export const MAX_SCALE = 2

const clampScale = (k: number) => Math.max(MIN_SCALE, Math.min(MAX_SCALE, k))

/** Множить масштаб на `factor`, лишаючи точку (px, py) екрана на місці. */
export function zoomAround(t: Transform, factor: number, px: number, py: number): Transform {
  const k = clampScale(t.k * factor)
  const f = k / t.k
  return { k, x: px - (px - t.x) * f, y: py - (py - t.y) * f }
}

/** Уся книга: ширина вписується, висота гортається (підписи лишаються читабельними), нижче пошуку. */
export function fitTransform(viewW: number, boardW: number): Transform {
  const k = boardW ? Math.min(1, (viewW - 48) / boardW) : 1
  return { k, x: (viewW - k * boardW) / 2, y: 88 }
}

/** Вписує прямокутник дошки у вікно (з запасом під панелі внизу). */
export function zoomToRect(
  r: { x: number; y: number; w: number; h: number },
  viewW: number,
  viewH: number,
): Transform {
  const vh = viewH - 90
  const k = Math.max(MIN_SCALE, Math.min(1.2, viewW / (r.w + 48), vh / (r.h + 48)))
  return {
    k,
    x: viewW / 2 - k * (r.x + r.w / 2),
    y: (vh + 10) / 2 - k * (r.y + r.h / 2),
  }
}

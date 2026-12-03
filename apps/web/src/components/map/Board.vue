<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import EdgeLayer from '@/components/map/EdgeLayer.vue'
import Icon from '@/components/ui/Icon.vue'
import {
  columnCount,
  fitTransform,
  layoutBoard,
  PH,
  pillGeometry,
  zoomAround,
  zoomToRect,
  type BoardEdge,
  type Section,
  type Transform,
} from '@/lib/boardLayout'
import { plural } from '@/lib/plural'

const props = defineProps<{
  secs: Section[]
  edges: BoardEdge[]
  known: Set<string>
  /** Теми, що входять у шлях (за роадмапом). */
  onPath: Set<string>
  focusId: string | null
  /** `null` — пошук не активний; інакше id збігів. */
  matches: Set<string> | null
  /** Ширина бічної шторки, яка закриє правий край карти після фокусу (0 у портреті). */
  sheetReserve?: number
}>()

const emit = defineEmits<{
  select: [id: string]
  background: []
}>()

const view = ref<HTMLElement | null>(null)
const width = ref(0)
const height = ref(0)
const t = ref<Transform>({ k: 1, x: 0, y: 0 })
/** Плавний перехід лише для програмних рухів (кнопки, фокус); жест і колесо рухають одразу. */
const smooth = ref(false)

// У jsdom розмірів немає: підставляємо планшетні.
const viewW = () => width.value || 1024
const viewH = () => height.value || 768

const geom = computed(() => pillGeometry(props.secs.flatMap((s) => s.spheres)))
// Колонки рахуємо за шириною без шторки (`outerW`): відкриття, закриття й проміжні
// кроки анімації падінгу дають ту саму кількість колонок, тож карта не перебудовується.
const outerW = ref(0)
const cols = computed(() => columnCount(outerW.value || 1024))
const layout = computed(() =>
  layoutBoard(props.secs, { cols: cols.value, pcol: geom.value.pcol, pw: geom.value.pw }),
)

// Сусіди сфокусованої картки (кінці видимих ребер) лишаються яскравими.
const near = computed(() => {
  const set = new Set<string>()
  if (props.focusId) for (const e of props.edges) set.add(e.src).add(e.dst)
  return set
})

function measure() {
  if (!view.value) return
  width.value = view.value.clientWidth
  height.value = view.value.clientHeight
  // Шторку в альбомній орієнтації дає `padding-right` на `.pv-main`: додаємо його назад.
  const host = view.value.closest('.pv-main')
  const pad = host ? parseFloat(getComputedStyle(host).paddingRight) || 0 : 0
  outerW.value = width.value + pad
}

function go(next: Transform, animate = true) {
  smooth.value = animate
  t.value = next
}

function fit(animate = false) {
  go(fitTransform(viewW(), layout.value.W), animate)
}

function zoomBy(factor: number) {
  go(zoomAround(t.value, factor, viewW() / 2, viewH() / 2))
}

function focusOn(id: string) {
  const p = layout.value.pos.get(id)
  if (!p) return
  const { pw } = geom.value
  // Шторка ще не відкрита (вікно не звузилося): лишаємо місце під неї ліворуч від шторки.
  const reserve = props.focusId ? 0 : (props.sheetReserve ?? 0)
  go(
    zoomToRect(
      { x: p.x - 260, y: p.y - 200, w: pw + 520, h: PH + 400 },
      viewW() - reserve,
      viewH(),
    ),
  )
}

function zoomSection(s: { x: number; y: number; w: number; h: number }) {
  go(zoomToRect(s, viewW(), viewH()))
}

defineExpose({ fit, zoomBy, focusOn })

let ro: ResizeObserver | null = null
onMounted(() => {
  measure()
  fit()
  if (typeof ResizeObserver !== 'undefined' && view.value) {
    ro = new ResizeObserver(measure)
    ro.observe(view.value)
  }
})
onBeforeUnmount(() => ro?.disconnect())

// Зміна кількості колонок перебудовує розкладку — вписуємо книгу заново.
watch(cols, () => void nextTick(() => fit()))
// Дані могли прийти пізніше за монтування (повтор після помилки).
watch(
  () => props.secs,
  (now, prev) => {
    if (!prev.length && now.length) void nextTick(() => fit())
  },
)

// ── Жести: один палець — панорама, два — масштаб, колесо — масштаб ──
const ptrs = new Map<number, { x: number; y: number }>()
let dragged = false
let captured = false
let startPt = { x: 0, y: 0 }

function local(x: number, y: number) {
  const r = view.value?.getBoundingClientRect()
  return { x: x - (r?.left ?? 0), y: y - (r?.top ?? 0) }
}

function onDown(e: PointerEvent) {
  if (e.button) return
  smooth.value = false
  if (!ptrs.size) {
    dragged = false
    captured = false
    startPt = { x: e.clientX, y: e.clientY }
  } else {
    dragged = true
  }
  ptrs.set(e.pointerId, { x: e.clientX, y: e.clientY })
}

function onMove(e: PointerEvent) {
  const prev = ptrs.get(e.pointerId)
  if (!prev) return
  const cur = { x: e.clientX, y: e.clientY }
  if (ptrs.size === 1) {
    if (!dragged && Math.hypot(cur.x - startPt.x, cur.y - startPt.y) > 6) {
      dragged = true
      // Захоплення лише після порогу: інакше `click` по картці перейшов би на область.
      view.value?.setPointerCapture?.(e.pointerId)
      captured = true
    }
    if (dragged) {
      t.value = { ...t.value, x: t.value.x + cur.x - prev.x, y: t.value.y + cur.y - prev.y }
    }
  } else if (ptrs.size === 2) {
    const other = [...ptrs.entries()].find(([id]) => id !== e.pointerId)![1]
    const d0 = Math.hypot(prev.x - other.x, prev.y - other.y)
    const d1 = Math.hypot(cur.x - other.x, cur.y - other.y)
    const m0 = { x: (prev.x + other.x) / 2, y: (prev.y + other.y) / 2 }
    const m1 = { x: (cur.x + other.x) / 2, y: (cur.y + other.y) / 2 }
    const c = local(m1.x, m1.y)
    const zoomed = d0 > 0 ? zoomAround(t.value, d1 / d0, c.x, c.y) : t.value
    t.value = { ...zoomed, x: zoomed.x + m1.x - m0.x, y: zoomed.y + m1.y - m0.y }
  }
  ptrs.set(e.pointerId, cur)
}

function onUp(e: PointerEvent) {
  ptrs.delete(e.pointerId)
  if (captured && !ptrs.size) {
    view.value?.releasePointerCapture?.(e.pointerId)
    captured = false
  }
}

function onWheel(e: WheelEvent) {
  smooth.value = false
  const c = local(e.clientX, e.clientY)
  t.value = zoomAround(t.value, Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0015)), c.x, c.y)
}

function onClick(e: MouseEvent) {
  const el = e.target as HTMLElement
  if (dragged) {
    dragged = false
    return
  }
  if (el === view.value || el.classList.contains('mp-board')) emit('background')
}

function onPill(id: string) {
  if (dragged) return
  emit('select', id)
}

const gridStyle = computed(() => ({
  backgroundPosition: `${t.value.x}px ${t.value.y}px`,
  backgroundSize: `${24 * t.value.k}px ${24 * t.value.k}px`,
}))
const boardStyle = computed(() => ({
  width: `${layout.value.W}px`,
  height: `${layout.value.H}px`,
  transform: `translate(${t.value.x}px,${t.value.y}px) scale(${t.value.k})`,
}))

function stateOf(id: string): 'known' | 'path' | 'off' {
  return props.known.has(id) ? 'known' : props.onPath.has(id) ? 'path' : 'off'
}
const STATE_TEXT = { known: 'знайома', path: 'у шляху', off: 'поза шляхом' } as const

function done(s: Section) {
  return s.spheres.filter((x) => props.known.has(x.id)).length
}
</script>

<template>
  <div
    ref="view"
    class="mp-view"
    :style="gridStyle"
    data-test="map-view"
    @pointerdown="onDown"
    @pointermove="onMove"
    @pointerup="onUp"
    @pointercancel="onUp"
    @wheel.prevent="onWheel"
    @click="onClick"
  >
    <div
      class="mp-board"
      :class="{ focusing: !!focusId, searching: !!matches, smooth }"
      :style="boardStyle"
      data-test="map-board"
    >
      <EdgeLayer
        :pos="layout.pos"
        :edges="edges"
        :pw="geom.pw"
        :width="layout.W"
        :height="layout.H"
        :focused="!!focusId"
      />
      <div
        v-for="s in layout.secs"
        :key="s.node.id"
        class="mp-sec"
        :style="{ left: `${s.x}px`, top: `${s.y}px`, width: `${s.w}px`, height: `${s.h}px` }"
        data-test="map-section"
      >
        <header @click.stop="zoomSection(s)">
          <b>{{ s.node.title }}</b>
          <small>
            {{ done(s) ? `${done(s)} з ` : ''
            }}{{ plural(s.spheres.length, 'тема', 'теми', 'тем') }}
          </small>
        </header>
      </div>
      <template v-for="s in layout.secs" :key="`p-${s.node.id}`">
        <button
          v-for="sp in s.spheres"
          :key="sp.id"
          type="button"
          class="mp-pill"
          :class="[
            stateOf(sp.id),
            {
              focus: sp.id === focusId,
              near: near.has(sp.id),
              match: matches?.has(sp.id),
            },
          ]"
          :style="{
            left: `${layout.pos.get(sp.id)!.x}px`,
            top: `${layout.pos.get(sp.id)!.y}px`,
            width: `${geom.pw}px`,
            height: `${PH}px`,
          }"
          :title="sp.name"
          :aria-label="`${sp.name}, ${STATE_TEXT[stateOf(sp.id)]}`"
          :data-id="sp.id"
          :data-state="stateOf(sp.id)"
          data-test="map-card"
          @click.stop="onPill(sp.id)"
        >
          <Icon v-if="known.has(sp.id)" name="check" />
          <span>{{ sp.name }}</span>
        </button>
      </template>
      <EdgeLayer
        overlay
        :pos="layout.pos"
        :edges="edges"
        :pw="geom.pw"
        :width="layout.W"
        :height="layout.H"
        :focused="!!focusId"
      />
    </div>
  </div>
</template>

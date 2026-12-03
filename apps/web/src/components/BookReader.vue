<script setup lang="ts">
import { computed, markRaw, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import { openPdf, type PdfPages } from '@/lib/pdf'
import { useProject } from '@/stores/project'

/**
 * Читалка сторінок теми. PDF показується оригінальними сторінками (PDF.js), EPUB і книга без
 * файлу — текстом сторінок. Кілька діапазонів («с. 12–15, 40») — перемикач угорі; «Читати далі»
 * дочитує наступні сторінки за діапазоном.
 */
const props = defineProps<{ ranges: [number, number][]; focusPage?: number | null }>()

const MORE = 3

interface Segment {
  start: number
  end: number
  pdf?: PdfPages
  text?: { page_no: number; text: string }[]
}

const project = useProject()
const active = ref(
  Math.max(
    0,
    props.ranges.findIndex(([a, b]) => inRange(props.focusPage, a, b)),
  ),
)
const segments = ref<Segment[]>([])
const mode = ref<'pdf' | 'text'>('pdf')
const loading = ref(false)
const error = ref('')
const atEnd = ref(false)
const pagesEl = ref<HTMLElement | null>(null)

const range = computed(() => props.ranges[active.value] ?? null)
const lastPage = computed(() => segments.value[segments.value.length - 1]?.end ?? null)

function inRange(page: number | null | undefined, a: number, b: number): boolean {
  return page != null && page >= a && page <= b
}

function label([a, b]: [number, number]): string {
  return a === b ? `с. ${a}` : `с. ${a}–${b}`
}

function pageNumbers(s: Segment): number[] {
  if (s.text) return s.text.map((p) => p.page_no)
  return Array.from({ length: s.pdf?.count ?? 0 }, (_, i) => s.start + i)
}

async function fetchSegment(start: number, end: number): Promise<Segment> {
  const id = project.projectId
  if (!id) throw new ApiError(0, 'no_project', 'Проєкт не відкрито')
  if (mode.value === 'pdf') {
    try {
      const pdf = await openPdf(await api.book.pagesPdf(id, start, end))
      // markRaw: документ PDF.js має приватні поля, реактивний проксі їх ламає.
      return { start, end: start + pdf.count - 1, pdf: markRaw(pdf) }
    } catch (e) {
      // EPUB, файл книги недоступний або PDF.js не розібрав файл — далі читаємо текстом.
      const fallback = !(e instanceof ApiError) || ['not_pdf', 'source_missing'].includes(e.code)
      if (!fallback) throw e
      mode.value = 'text'
    }
  }
  const out = await api.book.pages(id, start, end)
  return { start: out.start, end: out.end, text: out.pages }
}

// Номер поточного завантаження: відповідь старого (інший діапазон, закрита читалка)
// не потрапляє на екран, а її PDF одразу закривається.
let seq = 0

function stale(token: number): boolean {
  return token !== seq
}

function message(e: unknown): string {
  return e instanceof ApiError ? e.message : 'Не вдалося відкрити сторінки'
}

function clear() {
  for (const s of segments.value) s.pdf?.destroy()
  segments.value = []
}

async function load() {
  const token = ++seq
  const r = range.value
  clear()
  atEnd.value = false
  error.value = ''
  if (!r) {
    loading.value = false
    return
  }
  loading.value = true
  try {
    const seg = await fetchSegment(r[0], r[1])
    if (stale(token)) {
      seg.pdf?.destroy()
      return
    }
    segments.value = [seg]
    await paint(token)
    if (!stale(token)) scrollToFocus()
  } catch (e) {
    if (!stale(token)) error.value = message(e)
  } finally {
    if (!stale(token)) loading.value = false
  }
}

async function more() {
  const from = lastPage.value
  if (from == null || loading.value) return
  const token = seq
  loading.value = true
  error.value = ''
  try {
    const seg = await fetchSegment(from + 1, from + MORE)
    if (stale(token)) {
      seg.pdf?.destroy()
      return
    }
    segments.value = [...segments.value, seg]
    await paint(token)
  } catch (e) {
    if (stale(token)) return
    if (e instanceof ApiError && e.code === 'bad_range') atEnd.value = true
    else error.value = message(e)
  } finally {
    if (!stale(token)) loading.value = false
  }
}

/** Малює ще не намальовані сторінки PDF у їхні canvas, доки завантаження актуальне. */
async function paint(token: number) {
  await nextTick()
  const root = pagesEl.value
  if (!root) return
  const width = Math.min(root.clientWidth || 800, 900)
  for (const s of segments.value) {
    if (!s.pdf) continue
    for (let i = 0; i < s.pdf.count; i++) {
      if (stale(token)) return
      const canvas = root.querySelector<HTMLCanvasElement>(`canvas[data-page="${s.start + i}"]`)
      if (!canvas || canvas.dataset.done) continue
      canvas.dataset.done = '1'
      try {
        await s.pdf.render(i, canvas, width)
      } catch (e) {
        // Документ закрили посеред малювання (інший діапазон, закрита читалка) — це не помилка.
        if (stale(token)) return
        throw e
      }
    }
  }
}

function scrollToFocus() {
  const page = props.focusPage
  if (page == null) return
  const el = pagesEl.value?.querySelector<HTMLElement>(`[data-page-wrap="${page}"]`)
  el?.scrollIntoView?.({ block: 'start', behavior: 'auto' })
}

watch(active, load, { immediate: true })
onBeforeUnmount(() => {
  seq++
  clear()
})
</script>

<template>
  <div class="br" data-test="reader">
    <nav v-if="ranges.length > 1" class="br-tabs" aria-label="Діапазони сторінок">
      <button
        v-for="(r, i) in ranges"
        :key="i"
        class="br-tab"
        :class="{ on: i === active }"
        type="button"
        :aria-pressed="i === active"
        data-test="reader-range"
        @click="active = i"
      >
        {{ label(r) }}
      </button>
    </nav>

    <div ref="pagesEl" class="br-pages">
      <template v-for="s in segments" :key="`${s.start}-${s.end}`">
        <figure
          v-for="(n, i) in pageNumbers(s)"
          :key="n"
          class="br-page"
          :class="{ text: !!s.text }"
          :data-page-wrap="n"
          data-test="reader-page"
        >
          <canvas v-if="s.pdf" :data-page="n" :aria-label="`Сторінка ${n}`" />
          <div v-else class="br-text">{{ s.text?.[i]?.text }}</div>
          <figcaption>с. {{ n }}</figcaption>
        </figure>
      </template>

      <div v-if="loading" class="br-wait" role="status">
        <span class="br-sheet" /><span class="br-sheet" /><span class="br-sheet" />
        <span class="br-cap">Відкриваю сторінки…</span>
      </div>
      <div v-else-if="error" class="br-err" role="alert" data-test="reader-error">
        <p>{{ error }}</p>
        <button class="e-btn sm" type="button" @click="segments.length ? more() : load()">
          Повторити
        </button>
      </div>
      <div v-else-if="segments.length" class="br-more">
        <p v-if="atEnd">Це кінець книги.</p>
        <button v-else class="e-btn ghost" type="button" data-test="reader-more" @click="more">
          Читати далі · с. {{ (lastPage ?? 0) + 1 }}–{{ (lastPage ?? 0) + MORE }}
        </button>
      </div>
    </div>
  </div>
</template>

<style>
.br {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.br-tabs {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.br-tab {
  min-height: 40px;
  padding: 0 16px;
  border: 0;
  border-radius: 999px;
  background: var(--e-paper);
  box-shadow: inset 0 0 0 1px var(--e-line);
  color: var(--e-ink-2);
  font-size: 15px;
  font-variant-numeric: tabular-nums;
}
.br-tab.on {
  background: var(--e-acc-soft);
  box-shadow: inset 0 0 0 1.5px var(--e-acc);
  color: var(--e-acc-ink);
}
.br-pages {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 20px;
}
.br-page {
  width: 100%;
  max-width: 900px;
  margin: 0;
}
.br-page canvas {
  display: block;
  width: 100%;
  border-radius: 6px;
  background: #fff;
  box-shadow:
    0 1px 2px rgba(0, 0, 0, 0.12),
    0 8px 24px rgba(0, 0, 0, 0.12);
}
.br-text {
  max-width: 68ch;
  margin: 0 auto;
  padding: 28px 32px;
  border-radius: 6px;
  background: var(--e-paper);
  box-shadow: inset 0 0 0 1px var(--e-line);
  font: 400 17px/1.65 var(--e-serif);
  white-space: pre-wrap;
}
.br-page figcaption {
  margin-top: 8px;
  text-align: center;
  color: var(--e-ink-2);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
}
.br-wait {
  position: relative;
  display: grid;
  place-items: center;
  width: 100%;
  max-width: 420px;
  height: 260px;
}
.br-sheet {
  position: absolute;
  width: 150px;
  height: 200px;
  border-radius: 6px;
  background: var(--e-paper);
  box-shadow:
    inset 0 0 0 1px var(--e-line),
    0 8px 24px rgba(0, 0, 0, 0.12);
  animation: br-flip 1.8s var(--e-ease) infinite;
}
.br-sheet:nth-child(1) {
  transform: rotate(-6deg) translateX(-18px);
  animation-delay: 0s;
}
.br-sheet:nth-child(2) {
  transform: rotate(3deg);
  animation-delay: 0.2s;
}
.br-sheet:nth-child(3) {
  transform: rotate(8deg) translateX(18px);
  animation-delay: 0.4s;
}
.br-cap {
  position: absolute;
  bottom: 0;
  color: var(--e-ink-2);
  font-size: 14px;
}
@keyframes br-flip {
  50% {
    translate: 0 -8px;
  }
}
.br-err {
  color: var(--e-err);
  text-align: center;
}
.br-more {
  padding: 8px 0 4px;
  color: var(--e-ink-2);
}
@media (prefers-reduced-motion: reduce) {
  .br-sheet {
    animation: none;
  }
}
</style>

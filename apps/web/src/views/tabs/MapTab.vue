<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import Board from '@/components/map/Board.vue'
import Icon from '@/components/ui/Icon.vue'
import { edgesFor, sections, type Layer } from '@/lib/boardLayout'
import { usePortrait } from '@/lib/orientation'
import { plural } from '@/lib/plural'
import { useKnown } from '@/stores/known'
import { useProject } from '@/stores/project'

const route = useRoute()
const router = useRouter()
const store = useProject()
const known = useKnown()

const error = ref('')
const portrait = usePortrait()
// Ширина бічної шторки теми в альбомній орієнтації (див. `.pv-main.sheet-on`).
const SHEET_WIDTH = 444

async function load() {
  error.value = ''
  try {
    // Шлях потрібен лише для позначки «у шляху»: його відсутність не ламає карту.
    await Promise.all([
      store.graph ? null : store.loadGraph(),
      store.roadmap ? null : store.loadRoadmap().catch(() => null),
    ])
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити карту книги'
  }
}
onMounted(load)

const secs = computed(() => (store.graph ? sections(store.graph) : []))
const onPath = computed(() => new Set(store.roadmap?.stages.flatMap((s) => s.sphere_ids) ?? []))
const focusId = computed(() => (typeof route.query.topic === 'string' ? route.query.topic : null))

const LAYERS: { id: Layer; label: string }[] = [
  { id: 'prerequisite', label: 'Передумови' },
  { id: 'encompasses', label: 'Охоплює' },
  { id: 'association', label: 'Асоціації' },
]
const layers = ref(new Set<Layer>())
const edges = computed(() =>
  store.graph ? edgesFor(store.graph, layers.value, focusId.value) : [],
)

function toggleLayer(id: Layer) {
  const next = new Set(layers.value)
  if (!next.delete(id)) next.add(id)
  layers.value = next
}

// ── Пошук ──
const board = ref<InstanceType<typeof Board> | null>(null)
const query = ref('')
const term = computed(() => query.value.trim().toLowerCase())
const searching = computed(() => term.value.length >= 2)
const hits = computed(() =>
  searching.value
    ? secs.value.flatMap((s) =>
        s.spheres
          .filter((sp) => sp.name.toLowerCase().includes(term.value))
          .map((sp) => ({ id: sp.id, name: sp.name, section: s.node.title })),
      )
    : [],
)
const matches = computed(() => (searching.value ? new Set(hits.value.map((h) => h.id)) : null))

function clearSearch() {
  query.value = ''
}

function openTopic(id: string) {
  void router.push({ query: { ...route.query, topic: id } })
}

function pick(id: string) {
  clearSearch()
  board.value?.focusOn(id)
  openTopic(id)
}

function onBackground() {
  if (!focusId.value) return
  const query = { ...route.query }
  delete query.topic
  void router.replace({ query })
}

function onSearchKey(e: KeyboardEvent) {
  if (e.key === 'Escape') clearSearch()
  else if (e.key === 'Enter' && hits.value.length) pick(hits.value[0].id)
}
</script>

<template>
  <div v-if="error" class="e-col" role="alert" data-test="map-error">
    <p>{{ error }}</p>
    <button class="e-btn sm" type="button" data-test="map-retry" @click="load">Повторити</button>
  </div>
  <div v-else-if="!store.graph" class="e-col" role="status" data-test="map-loading">
    Завантажую карту книги…
  </div>
  <div v-else-if="!secs.length" class="e-col" data-test="map-empty">
    <h1 class="mp-empty-h">На карті поки нічого немає</h1>
    <p>У цій книзі не знайдено тем, тож будувати карту нема з чого.</p>
  </div>
  <div v-else class="mp" data-test="tab-map">
    <Board
      ref="board"
      :secs="secs"
      :edges="edges"
      :known="known.set"
      :on-path="onPath"
      :focus-id="focusId"
      :matches="matches"
      :sheet-reserve="portrait ? 0 : SHEET_WIDTH"
      @select="openTopic"
      @background="onBackground"
    />

    <div class="mp-search">
      <label>
        <Icon name="search" />
        <input
          v-model="query"
          type="search"
          placeholder="Знайти тему"
          autocomplete="off"
          aria-label="Знайти тему на карті"
          data-test="map-search"
          @keydown="onSearchKey"
        />
      </label>
      <div v-if="searching" class="mp-results" data-test="map-results">
        <button
          v-for="h in hits.slice(0, 6)"
          :key="h.id"
          type="button"
          data-test="map-result"
          @click="pick(h.id)"
        >
          <b>{{ h.name }}</b>
          <small>{{ h.section }}</small>
        </button>
        <p v-if="hits.length > 6">І ще {{ hits.length - 6 }} на карті</p>
        <p v-if="!hits.length">Нічого не знайдено. Спробуйте інше слово.</p>
      </div>
    </div>

    <div class="mp-legend" aria-hidden="true">
      <span><i class="known" />Знаю</span>
      <span><i class="path" />У шляху</span>
      <span class="count">
        {{ plural(store.graph.spheres.length, 'тема', 'теми', 'тем') }}
      </span>
    </div>

    <div class="mp-tools" role="group" aria-label="Зв'язки на карті">
      <button
        v-for="l in LAYERS"
        :key="l.id"
        type="button"
        class="mp-chip"
        :data-l="l.id"
        :aria-pressed="layers.has(l.id)"
        :data-test="`layer-${l.id}`"
        @click="toggleLayer(l.id)"
      >
        <i /><span>{{ l.label }}</span>
      </button>
    </div>

    <div class="mp-zoom">
      <button type="button" aria-label="Наблизити" data-test="zoom-in" @click="board?.zoomBy(1.3)">
        <svg class="e-svg" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 5v14M5 12h14" />
        </svg>
      </button>
      <button
        type="button"
        aria-label="Віддалити"
        data-test="zoom-out"
        @click="board?.zoomBy(1 / 1.3)"
      >
        <svg class="e-svg" viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14" /></svg>
      </button>
      <button type="button" aria-label="Уся книга" data-test="zoom-fit" @click="board?.fit(true)">
        <svg class="e-svg" viewBox="0 0 24 24" aria-hidden="true">
          <path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5" />
        </svg>
      </button>
    </div>
  </div>
</template>

<style>
.mp {
  position: relative;
  height: 100%;
  min-height: 520px;
  overflow: hidden;
}
.mp-empty-h {
  font: 600 24px/1.25 var(--e-serif);
  margin: 0 0 10px;
}
.mp-view {
  position: absolute;
  inset: 0;
  overflow: hidden;
  touch-action: none;
  background-color: var(--e-paper);
  background-image: radial-gradient(var(--e-line-2) 1px, transparent 1.2px);
  background-size: 24px 24px;
}
.mp-board {
  position: absolute;
  left: 0;
  top: 0;
  transform-origin: 0 0;
}
.mp-board.smooth {
  transition: transform 0.3s var(--e-ease);
}
@media (prefers-reduced-motion: reduce) {
  .mp-board.smooth {
    transition: none;
  }
}
.mp-edges {
  position: absolute;
  z-index: 1;
  left: 0;
  top: 0;
  overflow: visible;
  pointer-events: none;
}
.mp-edges.top {
  z-index: 3;
}
.mp-edge {
  fill: none;
  stroke-width: 1.5;
  transition: opacity 0.2s;
}
.mp-edge.on {
  stroke-width: 2.5;
}
.mp-edge.prerequisite {
  stroke: var(--e-prereq);
}
.mp-edge.encompasses {
  stroke: var(--e-acc);
}
.mp-edge.association {
  stroke: var(--e-hl-bar);
  stroke-dasharray: 4 5;
}
.mp-arr path {
  fill: none;
  stroke-width: 2;
  stroke-linecap: round;
  stroke-linejoin: round;
}
.mp-arr.prerequisite path {
  stroke: var(--e-prereq);
}
.mp-arr.encompasses path {
  stroke: var(--e-acc);
}
.mp-sec {
  position: absolute;
  border-radius: 20px;
  background: color-mix(in srgb, var(--e-card) 70%, transparent);
  box-shadow: 0 0 0 1px var(--e-line);
}
.mp-sec header {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  height: 56px;
  padding: 16px 18px 0;
  cursor: pointer;
}
.mp-sec header b {
  font: 600 17px/1.2 var(--e-serif);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mp-sec header small {
  color: var(--e-ink-2);
  font-size: 13px;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.mp-pill {
  position: absolute;
  z-index: 2;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 0 12px;
  border-radius: 10px;
  border: 0;
  background: var(--e-card);
  color: var(--e-ink);
  box-shadow: 0 0 0 1px var(--e-line);
  font-size: 14px;
  text-align: left;
  transition: opacity 0.2s;
}
.mp-pill span {
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.mp-pill.path {
  box-shadow: 0 0 0 2px var(--e-acc);
}
.mp-pill.known {
  background: var(--e-acc-soft);
  color: var(--e-acc-ink);
  box-shadow: none;
}
.mp-pill.match {
  box-shadow: 0 0 0 2px var(--e-hl-bar);
}
.mp-pill.focus {
  background: var(--e-ink);
  color: var(--e-paper);
  box-shadow: none;
}
.mp-board.focusing .mp-pill:not(.near):not(.focus) {
  opacity: 0.22;
}
.mp-board.searching .mp-pill:not(.match) {
  opacity: 0.22;
}

.mp-search {
  position: absolute;
  z-index: 4;
  left: 20px;
  top: 20px;
  width: min(340px, calc(100% - 40px));
}
.mp-search label {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 48px;
  padding: 0 14px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  color: var(--e-ink-2);
}
.mp-search label:focus-within {
  box-shadow:
    var(--e-shadow),
    0 0 0 2px var(--e-acc);
}
.mp-search input {
  flex: 1;
  min-width: 0;
  border: 0;
  background: none;
  font: 16px var(--e-sans);
  color: var(--e-ink);
  outline: none;
}
.mp-results {
  margin-top: 6px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  overflow: hidden;
}
.mp-results button {
  display: block;
  width: 100%;
  min-height: 52px;
  padding: 8px 14px;
  border: 0;
  background: none;
  color: var(--e-ink);
  text-align: left;
}
.mp-results button + button {
  border-top: 1px solid var(--e-line);
}
.mp-results b {
  display: block;
  font: 500 16px/1.3 var(--e-serif);
}
.mp-results small {
  color: var(--e-ink-2);
  font-size: 13px;
}
.mp-results p {
  margin: 0;
  padding: 14px;
  color: var(--e-ink-2);
  font-size: 15px;
}

.mp-legend {
  position: absolute;
  z-index: 3;
  right: 20px;
  top: 20px;
  display: flex;
  align-items: center;
  gap: 14px;
  min-height: 48px;
  padding: 0 14px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  color: var(--e-ink-2);
  font-size: 14px;
  pointer-events: none;
}
.mp-legend span {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.mp-legend i {
  width: 14px;
  height: 14px;
  border-radius: 5px;
  background: var(--e-card);
}
.mp-legend i.known {
  background: var(--e-acc-soft);
  box-shadow: 0 0 0 1px var(--e-acc);
}
.mp-legend i.path {
  box-shadow: 0 0 0 2px var(--e-acc);
}
.mp-legend .count {
  font-variant-numeric: tabular-nums;
}
@media (max-width: 1000px) {
  .mp-legend .count {
    display: none;
  }
}
@media (max-width: 820px) {
  .mp-legend {
    display: none;
  }
}

.mp-tools {
  position: absolute;
  z-index: 4;
  left: 20px;
  bottom: 20px;
  display: flex;
  gap: 6px;
  padding: 6px;
  border-radius: 16px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
}
.mp-chip {
  min-height: 44px;
  padding: 0 14px;
  border: 0;
  border-radius: 11px;
  background: none;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 15px;
  font-weight: 500;
  color: var(--e-ink-2);
  white-space: nowrap;
}
.mp-chip i {
  width: 18px;
  height: 0;
  border-top: 2px solid currentColor;
}
.mp-chip[data-l='prerequisite'] i {
  color: var(--e-prereq);
}
.mp-chip[data-l='encompasses'] i {
  color: var(--e-acc);
}
.mp-chip[data-l='association'] i {
  color: var(--e-hl-bar);
  border-top-style: dashed;
}
.mp-chip[aria-pressed='true'] {
  background: var(--e-line);
  color: var(--e-ink);
}
.mp-zoom {
  position: absolute;
  z-index: 4;
  right: 20px;
  bottom: 20px;
  display: flex;
  flex-direction: column;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  overflow: hidden;
}
.mp-zoom button {
  width: 48px;
  height: 48px;
  border: 0;
  background: none;
  display: grid;
  place-items: center;
  color: var(--e-ink-2);
}
.mp-zoom button + button {
  border-top: 1px solid var(--e-line);
}
</style>

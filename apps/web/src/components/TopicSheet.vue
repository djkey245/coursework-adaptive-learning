<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { SphereCard } from '@/api/types'
import BookReader from '@/components/BookReader.vue'
import Modal from '@/components/Modal.vue'
import TopicCheck from '@/components/TopicCheck.vue'
import Icon from '@/components/ui/Icon.vue'
import { pageCount, rangesText, readingRanges } from '@/lib/pages'
import { plural } from '@/lib/plural'
import { useKnown } from '@/stores/known'
import { useProject } from '@/stores/project'

const props = defineProps<{ sphereId: string }>()
const emit = defineEmits<{ select: [id: string] }>()

const UNIT_TYPES: Record<string, string> = {
  fact: 'Факт',
  definition: 'Визначення',
  principle: 'Принцип',
  procedure: 'Процедура',
}

const project = useProject()
const known = useKnown()

const card = ref<SphereCard | null>(null)
/** Відкрита читалка: `null` — закрита; число — сторінка, до якої прокрутити. */
const reader = ref<{ page: number | null } | null>(null)
const error = ref('')
const loading = ref(false)

async function load() {
  const id = props.sphereId
  const projectId = project.projectId
  if (!projectId) return
  loading.value = true
  error.value = ''
  card.value = null
  try {
    const fresh = await api.book.sphere(projectId, id)
    if (props.sphereId === id) card.value = fresh
  } catch (e) {
    if (props.sphereId !== id) return
    error.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити тему'
  } finally {
    if (props.sphereId === id) loading.value = false
  }
}

watch(() => props.sphereId, load, { immediate: true })

const isKnown = computed(() => known.set.has(props.sphereId))

/** Де в книзі тема: сторінки її ідей, зведені в діапазони для читання. */
const reading = computed(() => readingRanges(card.value?.units ?? []))
/** Розділ книги, до якого прив'язана тема (з дерева, якщо граф уже завантажено). */
const section = computed(() => {
  const nodeId = card.value?.sphere.doc_node_id
  return nodeId ? (project.graph?.tree.find((n) => n.id === nodeId)?.title ?? null) : null
})

function statusOf(id: string): string {
  return known.set.has(id) ? 'known' : ''
}

function pages(u: { page_start: number; page_end: number }): string {
  return u.page_start === u.page_end ? `с. ${u.page_start}` : `с. ${u.page_start}–${u.page_end}`
}
</script>

<template>
  <div class="ts" data-test="topic-sheet">
    <p v-if="loading" role="status">Завантажую…</p>
    <div v-else-if="error" role="alert" data-test="topic-error">
      <p class="ts-err">{{ error }}</p>
      <button class="e-btn sm" type="button" @click="load">Повторити</button>
    </div>
    <template v-else-if="card">
      <h2>{{ card.sphere.name }}</h2>
      <p class="ts-desc">{{ card.sphere.description }}</p>
      <div class="ts-facts">
        <span>{{ plural(card.sphere.unit_count, 'ідея', 'ідеї', 'ідей') }}</span>
      </div>
      <button
        v-if="reading.length"
        class="ts-read"
        type="button"
        data-test="topic-pages"
        @click="reader = { page: null }"
      >
        <Icon name="book" />
        <span>
          <b>Що прочитати:</b> {{ rangesText(reading) }}
          <small>
            {{ plural(pageCount(reading), 'сторінка', 'сторінки', 'сторінок')
            }}<template v-if="section"> · {{ section }}</template>
          </small>
        </span>
        <span class="ts-go">Читати</span>
      </button>
      <button
        class="e-btn wide"
        :class="{ ghost: isKnown }"
        type="button"
        data-test="topic-known"
        @click="known.markWithUndo([card.sphere.id], !isKnown)"
      >
        {{ isKnown ? 'Зняти відмітку «Знаю»' : 'Я це вже знаю' }}
      </button>
      <TopicCheck
        v-if="card.sphere.unit_count"
        :sphere-id="card.sphere.id"
        :topic="card.sphere.name"
        :reading="rangesText(reading)"
        @read="(page) => (reader = { page })"
      />
      <Modal
        v-if="reader && reading.length"
        :label="`Читання: ${card.sphere.name}`"
        size="lg"
        @close="reader = null"
      >
        <template #title>
          <div class="ts-rhead">
            <small
              >{{ rangesText(reading) }}<template v-if="section"> · {{ section }}</template></small
            >
            <b>{{ card.sphere.name }}</b>
          </div>
        </template>
        <BookReader :ranges="reading" :focus-page="reader.page" />
      </Modal>

      <h3>Спирається на</h3>
      <button
        v-for="n in card.prerequisites"
        :key="n.id"
        class="ts-rel"
        type="button"
        data-test="topic-rel"
        @click="emit('select', n.id)"
      >
        <i class="ts-dot" :class="statusOf(n.id)" />
        <span>{{ n.name }}</span>
        <Icon name="chevron" />
      </button>
      <p v-if="!card.prerequisites.length" class="ts-empty">Нічого, можна починати одразу.</p>

      <h3>Відкриває</h3>
      <button
        v-for="n in card.dependents"
        :key="n.id"
        class="ts-rel"
        type="button"
        data-test="topic-rel"
        @click="emit('select', n.id)"
      >
        <i class="ts-dot" :class="statusOf(n.id)" />
        <span>{{ n.name }}</span>
        <Icon name="chevron" />
      </button>
      <p v-if="!card.dependents.length" class="ts-empty">Це одна з кінцевих тем.</p>

      <h3>Ідеї теми</h3>
      <div v-for="u in card.units" :key="u.id" class="ts-unit" data-test="topic-unit">
        <span>{{ UNIT_TYPES[u.type] ?? u.type }}, {{ pages(u) }}</span>
        {{ u.text }}
        <q v-if="u.quote">{{ u.quote }}</q>
      </div>
    </template>
  </div>
</template>

<style>
.ts h2 {
  font: 600 26px/1.2 var(--e-serif);
  letter-spacing: -0.01em;
  margin: 6px 0 10px;
  text-wrap: balance;
}
.ts-desc {
  margin: 0 0 14px;
}
.ts-facts {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 18px;
  color: var(--e-ink-2);
  font-size: 14px;
  margin-bottom: 18px;
}
.ts-read {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  width: 100%;
  border: 0;
  text-align: left;
  padding: 14px 16px;
  margin-bottom: 18px;
  border-radius: 14px;
  background: var(--e-acc-soft);
  color: var(--e-ink);
  font-size: 15px;
  line-height: 1.45;
}
.ts-read > svg {
  flex: none;
  margin-top: 2px;
  color: var(--e-acc-ink);
}
.ts-read > span:nth-of-type(1) {
  flex: 1;
}
.ts-go {
  align-self: center;
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--e-acc);
  color: var(--e-card);
  font-size: 14px;
  font-weight: 600;
}
.ts-read:active {
  filter: brightness(0.96);
}
.ts-rhead {
  display: grid;
}
.ts-rhead small {
  color: var(--e-ink-2);
  font-size: 13px;
}
.ts-rhead b {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ts-read small {
  display: block;
  color: var(--e-ink-2);
  font-size: 13px;
  margin-top: 2px;
}
.ts h3 {
  font-weight: 600;
  font-size: 15px;
  margin: 26px 0 6px;
}
.ts-err {
  color: var(--e-err);
}
.ts-rel {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 48px;
  padding: 8px 0;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  font: 400 16px/1.35 var(--e-serif);
}
.ts-rel > span {
  flex: 1;
}
.ts-rel + .ts-rel {
  border-top: 1px solid var(--e-line);
}
.ts-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
  box-shadow: inset 0 0 0 2px var(--e-line-2);
}
.ts-dot.known {
  background: var(--e-acc);
  box-shadow: none;
}
.ts-empty {
  color: var(--e-ink-2);
  margin: 0;
  font-size: 15px;
}
.ts-unit {
  padding: 10px 0;
  font: 400 16px/1.5 var(--e-serif);
}
.ts-unit + .ts-unit {
  border-top: 1px solid var(--e-line);
}
.ts-unit q {
  display: block;
  margin-top: 6px;
  font: italic 14px/1.5 var(--e-serif);
  color: var(--e-ink-2);
  quotes: '«' '»';
}
.ts-unit span {
  display: block;
  font: 400 13px/1.4 var(--e-sans);
  color: var(--e-ink-2);
  margin-bottom: 2px;
}
.e-btn.ghost {
  background: var(--e-line);
  color: var(--e-ink) !important;
}
.ts-rel .e-svg {
  transform: rotate(-90deg);
  color: var(--e-ink-2);
}
</style>

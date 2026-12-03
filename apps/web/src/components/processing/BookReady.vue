<script setup lang="ts">
import { computed } from 'vue'
import type { Project, Roadmap, RunCounts } from '@/api/types'
import BookCover from '@/components/BookCover.vue'
import { minutesText } from '@/lib/format'
import { plural } from '@/lib/plural'

const props = defineProps<{
  project: Project
  roadmap: Roadmap | null
  counts?: RunCounts
  /** Кількість тем у графі (після злиття, як на карті); якщо графа ще немає — з лічильників обробки. */
  spheres?: number | null
  /** «До» — тривалість шляху (хв) до відповідей воронки, якщо збережена. */
  before: number | null
  hoursPerWeek: number | null
}>()
defineEmits<{ open: []; library: [] }>()

const total = computed(() => props.roadmap?.total_minutes)
const facts = computed(() => {
  const list: { n: number; label: string }[] = []
  const add = (n: number, one: string, few: string, many: string) =>
    list.push({ n, label: plural(n, one, few, many).slice(String(n).length + 1) })
  const spheres = props.spheres ?? props.counts?.spheres
  if (typeof spheres === 'number') add(spheres, 'тема', 'теми', 'тем')
  if (props.roadmap) add(props.roadmap.stages.length, 'етап', 'етапи', 'етапів')
  if (typeof props.counts?.units === 'number') add(props.counts.units, 'ідея', 'ідеї', 'ідей')
  return list
})
const mastery = computed(() => {
  const m = props.roadmap?.mastery
  if (!m) return ''
  return `Знаєте ${plural(m.known.length, 'тему', 'теми', 'тем')}, повторити ${m.review.length}, підтягнути ${m.focus.length}`
})
const weeks = computed(() => props.roadmap?.weeks?.length ?? 0)
const changed = computed(
  () => props.before !== null && typeof total.value === 'number' && props.before !== total.value,
)
</script>

<template>
  <section class="br" data-test="book-ready">
    <BookCover :id="project.id" :title="project.title" size="l" />
    <h2>Книга готова</h2>
    <p class="br-title">{{ project.title }}</p>

    <p v-if="mastery" class="br-mastery" data-test="mastery">{{ mastery }}</p>

    <div v-if="facts.length" class="br-facts" data-test="facts">
      <div v-for="f in facts" :key="f.label">
        <b>{{ f.n }}</b>
        <span>{{ f.label }}</span>
      </div>
    </div>

    <div v-if="typeof total === 'number'" class="br-plan">
      <p data-test="total">
        Шлях займе близько <b>{{ minutesText(total, false) }}</b>.
      </p>
      <p v-if="changed" data-test="before-after">
        З урахуванням ваших відповідей: {{ minutesText(total) }} замість
        {{ minutesText(before as number, false) }}.
      </p>
      <p v-if="weeks" data-test="weeks">
        За вашого темпу{{ hoursPerWeek ? ` (${hoursPerWeek} год на тиждень)` : '' }} це
        {{ plural(weeks, 'тиждень', 'тижні', 'тижнів') }}.
      </p>
    </div>

    <div class="br-actions">
      <button class="e-btn" type="button" data-test="open-path" @click="$emit('open')">
        Відкрити шлях
      </button>
      <button class="e-link" type="button" @click="$emit('library')">До бібліотеки</button>
    </div>
  </section>
</template>

<style>
.br {
  max-width: 640px;
  margin: 0 auto;
  padding: 48px 24px;
}
.br h2 {
  font: 600 32px/1.15 var(--e-serif);
  margin: 18px 0 8px;
}
.br-title {
  color: var(--e-ink-2);
  margin: 0;
  overflow-wrap: anywhere;
}
.br-mastery {
  margin: 18px 0 0;
  font-weight: 600;
}
.br-facts {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 12px;
  margin: 24px 0;
}
.br-facts div {
  padding: 16px;
  border-radius: 16px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
}
.br-facts b {
  display: block;
  font: 600 26px var(--e-serif);
  font-variant-numeric: tabular-nums;
}
.br-facts span {
  color: var(--e-ink-2);
  font-size: 14px;
}
.br-plan {
  padding: 20px;
  border-radius: 18px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
  margin-bottom: 24px;
}
.br-plan p {
  margin: 0 0 8px;
}
.br-plan p:last-child {
  margin-bottom: 0;
}
.br-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
</style>

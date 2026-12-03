<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { Project, Roadmap } from '@/api/types'
import { minutesText } from '@/lib/format'
import { plural } from '@/lib/plural'
import BookCover from './BookCover.vue'

const props = defineProps<{ project: Project }>()

const roadmap = ref<Roadmap | null>(null)
/** Шляху ще немає (409 plan_required / goal_unclear / not_ready) або книга без плану. */
const needsPlan = ref(false)

const ready = computed(() => props.project.book.status === 'done')
// Відмічені теми лишаються в етапах (`marks.known`): рахуємо лише ті, що треба вивчити.
function todo(s: Roadmap['stages'][number]): number {
  const done = new Set(s.marks?.known ?? [])
  return s.sphere_ids.filter((id) => !done.has(id)).length
}
const stage = computed(() => roadmap.value?.stages.find((s) => todo(s) > 0) ?? null)
const topicCount = computed(() => roadmap.value?.stages.reduce((n, s) => n + todo(s), 0) ?? 0)

async function loadRoadmap() {
  roadmap.value = null
  needsPlan.value = false
  if (!ready.value) return
  if (!props.project.plan.has_roadmap) {
    needsPlan.value = true
    return
  }
  try {
    roadmap.value = await api.plan.roadmap(props.project.id)
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) needsPlan.value = true
    // Інші збої: картка лишається з кнопкою «Відкрити».
  }
}

watch(() => [props.project.id, ready.value, props.project.plan.has_roadmap], loadRoadmap, {
  immediate: true,
})
</script>

<template>
  <section class="c-hero" aria-label="Продовжити" data-test="continue">
    <BookCover :id="project.id" :title="project.title" size="l" />
    <div>
      <div class="k">Продовжити</div>
      <h3>{{ project.title }}</h3>
      <p v-if="stage" class="next">
        Наступний етап: <b>{{ stage.title ?? `Етап ${stage.index + 1}` }}</b>
      </p>
      <p v-else-if="needsPlan" class="next">Шлях ще не складено.</p>
      <p v-else-if="!ready" class="next">Книга ще обробляється.</p>
      <div v-if="roadmap" class="c-meta">
        <span>{{ plural(topicCount, 'тема', 'теми', 'тем') }}</span>
        <span v-if="roadmap.total_minutes">{{ minutesText(roadmap.total_minutes) }}</span>
      </div>
      <div class="e-actions">
        <RouterLink class="e-btn sm" :to="`/projects/${project.id}`">
          {{ needsPlan ? 'Скласти шлях' : 'Відкрити шлях' }}
        </RouterLink>
      </div>
    </div>
  </section>
</template>

<style>
.c-hero {
  display: grid;
  /* minmax(0, …): довга назва без пробілів не розпирає картку ширше за екран. */
  grid-template-columns: auto minmax(0, 1fr);
  gap: 28px;
  align-items: center;
  padding: 28px;
  border-radius: 22px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
}
.c-hero .k {
  color: var(--e-ink-2);
  font-size: 15px;
}
.c-hero h3 {
  font: 600 28px/1.2 var(--e-serif);
  margin: 4px 0 14px;
  text-wrap: balance;
  overflow-wrap: anywhere;
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
}
.c-hero .next {
  margin: 0 0 18px;
  font-size: 16px;
}
.c-hero .next b {
  font: 500 17px var(--e-serif);
}
.c-meta {
  display: flex;
  justify-content: flex-start;
  gap: 16px;
  color: var(--e-ink-2);
  font-size: 14px;
  margin-bottom: 8px;
  font-variant-numeric: tabular-nums;
}
.c-hero .e-actions {
  margin-top: 20px;
}
</style>

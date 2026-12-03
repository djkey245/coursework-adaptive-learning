<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import Sheet from '@/components/Sheet.vue'
import SkillCard, { type SkillTopic } from '@/components/skills/SkillCard.vue'
import SkillSheet from '@/components/skills/SkillSheet.vue'
import { useKnown } from '@/stores/known'
import { useProject } from '@/stores/project'

const route = useRoute()
const router = useRouter()
const store = useProject()
const known = useKnown()

const error = ref('')
const expanded = ref(new Set<string>())

async function load() {
  error.value = ''
  try {
    await Promise.all([
      store.skills ? null : store.loadSkills(),
      store.roadmap ? null : store.loadRoadmap(),
      store.graph ? null : store.loadGraph(),
    ])
  } catch (e) {
    error.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити навички'
  }
}
onMounted(load)

const ready = computed(() => !!store.skills && !!store.roadmap && !!store.graph)
const sorted = computed(() => [...(store.skills ?? [])].sort((a, b) => a.ordinal - b.ordinal))
const sphereNames = computed(() => new Map((store.graph?.spheres ?? []).map((s) => [s.id, s.name])))
const progressById = computed(
  () => new Map((store.roadmap?.skills ?? []).map((p) => [p.skill_id, p])),
)

function topicsOf(ids: string[]): SkillTopic[] {
  return ids.flatMap((id) => {
    const name = sphereNames.value.get(id)
    return name ? [{ id, name, known: known.set.has(id) }] : []
  })
}

const sheetSkill = computed(() => {
  const id = route.query.skillSheet
  return typeof id === 'string' ? (sorted.value.find((s) => s.id === id) ?? null) : null
})

function toggle(id: string) {
  const next = new Set(expanded.value)
  if (!next.delete(id)) next.add(id)
  expanded.value = next
}

function openSheet(id: string) {
  void router.push({ query: { ...route.query, skillSheet: id } })
}

function closeSheet() {
  const query = { ...route.query }
  delete query.skillSheet
  void router.replace({ query })
}

/** Тема з картки чи шторки відкриває шторку теми (її рендерить ProjectView). */
function openTopic(id: string) {
  const query: Record<string, unknown> = { ...route.query }
  delete query.skillSheet
  query.topic = id
  void router.push({ query: query as typeof route.query })
}

function showOnPath(id: string) {
  void router.push({ path: `/projects/${String(route.params.id)}/path`, query: { skill: id } })
}
</script>

<template>
  <div v-if="error" class="e-col" role="alert" data-test="skills-error">
    <p>{{ error }}</p>
    <button class="e-btn sm" type="button" data-test="skills-retry" @click="load">Повторити</button>
  </div>
  <div v-else-if="!ready" class="e-col" role="status" data-test="skills-loading">
    Завантажую навички…
  </div>
  <div v-else-if="!sorted.length" class="e-col sk-empty" data-test="skills-empty">
    <h1>Для цієї книги навички ще не згенеровано</h1>
    <p>
      Ця книга була опрацьована до появи кроку навичок, тому групувати теми в навички нема з чого.
      Шлях і карта книги працюють як звичайно.
    </p>
  </div>
  <div v-else class="sk-wrap" data-test="tab-skills">
    <div class="sk-grid">
      <SkillCard
        v-for="s in sorted"
        :key="s.id"
        :skill="s"
        :progress="progressById.get(s.id) ?? null"
        :topics="topicsOf(s.sphere_ids)"
        :expanded="expanded.has(s.id)"
        @open="openSheet(s.id)"
        @toggle="toggle(s.id)"
        @topic="openTopic"
      />
    </div>
  </div>

  <Sheet v-if="sheetSkill && ready" label="Навичка" @close="closeSheet">
    <SkillSheet
      :key="sheetSkill.id"
      :skill="sheetSkill"
      :progress="progressById.get(sheetSkill.id) ?? null"
      :topics="topicsOf(sheetSkill.sphere_ids)"
      @show="showOnPath(sheetSkill.id)"
      @topic="openTopic"
    />
  </Sheet>
</template>

<style>
.sk-wrap {
  max-width: 1100px;
  margin: 0 auto;
  padding: 28px 24px 120px;
}
.sk-grid {
  display: grid;
  grid-template-columns: 1fr;
  gap: 16px;
  align-items: start;
}
@media (min-width: 1024px) and (orientation: landscape) {
  .sk-grid {
    grid-template-columns: 1fr 1fr;
  }
}
.sk-empty h1 {
  font: 600 24px/1.25 var(--e-serif);
  margin: 0 0 10px;
}
.sk-empty p {
  color: var(--e-ink-2);
}
</style>

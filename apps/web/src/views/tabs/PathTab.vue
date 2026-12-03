<script setup lang="ts">
import { computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import Icon from '@/components/ui/Icon.vue'
import NextTopic from '@/components/path/NextTopic.vue'
import StageList from '@/components/path/StageList.vue'
import { stageTitles } from '@/lib/stages'
import { minutesText } from '@/lib/format'
import { useKnown } from '@/stores/known'
import { useProject } from '@/stores/project'

const route = useRoute()
const router = useRouter()
const store = useProject()
const known = useKnown()

const spheres = computed(() => new Map((store.graph?.spheres ?? []).map((s) => [s.id, s])))
const names = computed(() => new Map([...spheres.value].map(([id, s]) => [id, s.name])))

// Склад етапів стабільний: відмічені теми лишаються на місці з позначкою «Знаю»,
// а не зникають і не тягнуть уперед теми з наступних етапів.
const stages = computed(() => {
  const road = store.roadmap
  if (!road || !store.graph) return []
  const titles = stageTitles(road.stages, store.graph)
  return road.stages
    .map((s, i) => ({
      index: i,
      title: titles[i],
      minutes: s.minutes,
      marks: s.marks,
      ids: s.sphere_ids,
    }))
    .filter((s) => s.ids.length)
})

/** Наступна тема — перша невідмічена за порядком шляху; її етап — поточний. */
const next = computed(() => {
  for (const stage of stages.value) {
    const id = stage.ids.find((sid) => !known.set.has(sid))
    if (id === undefined) continue
    const sphere = spheres.value.get(id)
    return sphere ? { id, sphere, stage } : null
  }
  return null
})

// Відмічені теми поза шляхом (наприклад, з карти) — окремим блоком, щоб їх можна було повернути.
const knownIds = computed(() => {
  const inPath = new Set(stages.value.flatMap((s) => s.ids))
  return [...known.set].filter((id) => !inPath.has(id))
})

const skill = computed(() => {
  const id = route.query.skill
  return typeof id === 'string' ? (store.skills?.find((s) => s.id === id) ?? null) : null
})
const highlighted = computed(() => new Set(skill.value?.sphere_ids ?? []))

const selectedId = computed(() =>
  typeof route.query.topic === 'string' ? route.query.topic : null,
)

const notices = computed(() => {
  const road = store.roadmap
  const list = [...(road?.warnings ?? [])]
  if (road?.fits_deadline === false)
    list.unshift('За поточного темпу шлях не вкладається у термін.')
  return list
})

function openTopic(id: string) {
  void router.push({ query: { ...route.query, topic: id } })
}

function clearSkill() {
  const query = { ...route.query }
  delete query.skill
  void router.replace({ query })
}
</script>

<template>
  <div
    v-if="!store.roadmap || !store.graph"
    class="e-col pt-load"
    role="status"
    aria-live="polite"
    data-test="path-loading"
  >
    <p class="pt-load-msg"><i />Складаю ваш шлях…</p>
    <div class="pt-sk-next" aria-hidden="true">
      <span class="pt-sk-bar w25" />
      <span class="pt-sk-bar w70 tall" />
      <span class="pt-sk-bar w90" />
      <span class="pt-sk-bar w60" />
      <span class="pt-sk-btn" />
    </div>
    <div class="pt-sk-list" aria-hidden="true">
      <div v-for="i in 4" :key="i" class="pt-sk-row">
        <span class="pt-sk-dot" />
        <div class="pt-sk-col">
          <span class="pt-sk-bar w65" />
          <span class="pt-sk-bar w35 sm" />
        </div>
      </div>
    </div>
  </div>
  <div v-else class="e-col" data-test="tab-path">
    <div v-if="skill" class="pt-chip" data-test="skill-chip">
      <span>Навичка: {{ skill.name }}</span>
      <button type="button" aria-label="Прибрати підсвічування" @click="clearSkill">
        <Icon name="close" />
      </button>
    </div>

    <div v-if="notices.length" class="pt-warn" role="status" data-test="path-warnings">
      <p v-for="n in notices" :key="n">{{ n }}</p>
    </div>

    <NextTopic
      v-if="next"
      :name="next.sphere.name"
      :description="next.sphere.description"
      :stage-number="stages.indexOf(next.stage) + 1"
      :stage-count="stages.length"
      :ideas="next.sphere.unit_count"
      :minutes="next.stage.minutes"
      @open="openTopic(next.id)"
      @know="known.markWithUndo([next.id], true)"
    />
    <section v-else class="e-next" data-test="path-empty">
      <h1>
        {{ stages.length ? 'Усі теми шляху позначено як знайомі' : 'У шляху немає тем' }}
      </h1>
      <p>Зніміть відмітку з теми або перегляньте карту книги.</p>
    </section>

    <div v-if="store.roadmap.total_minutes != null && stages.length" class="e-sum">
      <span>Залишилось близько {{ minutesText(store.roadmap.total_minutes, false) }}</span>
    </div>

    <StageList
      v-if="stages.length"
      :stages="stages"
      :names="names"
      :known="known.set"
      :highlighted="highlighted"
      :current-id="next?.id ?? null"
      :current-stage="next?.stage.index ?? null"
      :selected-id="selectedId"
      @open="openTopic"
      @know-stage="known.markWithUndo($event, true)"
    />

    <details v-if="knownIds.length" class="pt-known" data-test="known-block">
      <summary>Вже знаю поза шляхом ({{ knownIds.length }})</summary>
      <div v-for="id in knownIds" :key="id" class="pt-krow" data-test="known-row">
        <button class="pt-kname" type="button" @click="openTopic(id)">
          {{ names.get(id) ?? id }}
        </button>
        <button
          class="e-link"
          type="button"
          data-test="known-return"
          @click="known.markWithUndo([id], false)"
        >
          Зняти відмітку
        </button>
      </div>
    </details>
  </div>
</template>

<style>
.e-col {
  max-width: 680px;
  margin: 0 auto;
  padding: 28px 24px 120px;
}
.e-sum {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  margin: 22px 0 8px;
  font-size: 14px;
  color: var(--e-ink-2);
}
.pt-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 16px;
  padding: 0 4px 0 16px;
  border-radius: 999px;
  background: var(--e-hl);
  box-shadow: 0 0 0 1px var(--e-hl-bar);
  font-size: 15px;
}
.pt-chip button {
  display: grid;
  place-items: center;
  width: 44px;
  height: 44px;
  border: 0;
  background: none;
  color: inherit;
}
.pt-warn {
  margin-bottom: 16px;
  padding: 12px 16px;
  border-radius: 14px;
  background: var(--e-hl);
  box-shadow: 0 0 0 1px var(--e-hl-bar);
  font-size: 15px;
}
.pt-warn p {
  margin: 0;
}
.pt-warn p + p {
  margin-top: 6px;
}
.pt-known {
  margin-top: 28px;
  border-top: 1px solid var(--e-line);
}
.pt-known summary {
  display: flex;
  align-items: center;
  min-height: 52px;
  font-weight: 600;
  font-size: 15px;
  cursor: pointer;
}
.pt-krow {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  min-height: 52px;
  border-top: 1px solid var(--e-line);
}
.pt-kname {
  min-height: 44px;
  flex: 1;
  border: 0;
  background: none;
  color: var(--e-ink-2);
  text-align: left;
  font: 500 16px/1.35 var(--e-serif);
}
.pt-load {
  display: grid;
  gap: 20px;
}
.pt-load-msg {
  display: flex;
  align-items: center;
  gap: 10px;
  margin: 0;
  color: var(--e-ink-2);
  font-size: 15px;
}
.pt-load-msg i {
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px var(--e-acc);
  animation: pt-pulse 1.2s var(--e-ease) infinite;
}
.pt-sk-next {
  display: grid;
  gap: 12px;
  padding: 24px;
  border-radius: 20px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
}
.pt-sk-list {
  display: grid;
  gap: 12px;
  margin-top: 8px;
}
.pt-sk-row {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 14px 4px;
  border-top: 1px solid var(--e-line);
}
.pt-sk-row:first-child {
  border-top: 0;
}
.pt-sk-col {
  flex: 1;
  display: grid;
  gap: 8px;
}
.pt-sk-dot,
.pt-sk-bar,
.pt-sk-btn {
  display: block;
  background: linear-gradient(
      100deg,
      transparent 20%,
      color-mix(in srgb, var(--e-ink) 8%, transparent) 40%,
      transparent 60%
    )
    var(--e-line);
  background-size: 220% 100%;
  animation: pt-shine 1.6s linear infinite;
}
.pt-sk-dot {
  flex: none;
  width: 32px;
  height: 32px;
  border-radius: 50%;
}
.pt-sk-bar {
  height: 14px;
  border-radius: 8px;
}
.pt-sk-bar.tall {
  height: 24px;
  margin: 2px 0 4px;
}
.pt-sk-bar.sm {
  height: 11px;
}
.pt-sk-bar.w25 {
  width: 25%;
}
.pt-sk-bar.w35 {
  width: 35%;
}
.pt-sk-bar.w60 {
  width: 60%;
}
.pt-sk-bar.w65 {
  width: 65%;
}
.pt-sk-bar.w70 {
  width: 70%;
}
.pt-sk-bar.w90 {
  width: 90%;
}
.pt-sk-btn {
  width: 148px;
  height: 44px;
  margin-top: 8px;
  border-radius: 12px;
}
@keyframes pt-shine {
  from {
    background-position: 120% 0;
  }
  to {
    background-position: -100% 0;
  }
}
@keyframes pt-pulse {
  50% {
    box-shadow:
      inset 0 0 0 2px var(--e-acc),
      0 0 0 5px color-mix(in srgb, var(--e-acc) 22%, transparent);
  }
}
@media (prefers-reduced-motion: reduce) {
  .pt-load-msg i,
  .pt-sk-dot,
  .pt-sk-bar,
  .pt-sk-btn {
    animation: none;
  }
}
</style>

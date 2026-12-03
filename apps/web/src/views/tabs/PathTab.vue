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
  <div v-if="!store.roadmap || !store.graph" class="e-col" role="status" data-test="path-loading">
    Завантажую шлях…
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
</style>

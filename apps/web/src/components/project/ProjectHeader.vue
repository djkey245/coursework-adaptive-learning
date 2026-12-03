<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import GoalForm from '@/components/GoalForm.vue'
import BaseQuestions from '@/components/processing/BaseQuestions.vue'
import Sheet from '@/components/Sheet.vue'
import Icon from '@/components/ui/Icon.vue'
import TabBar from '@/components/project/TabBar.vue'
import { minutesText } from '@/lib/format'
import { useKnown } from '@/stores/known'
import { useLibrary } from '@/stores/library'
import { useProject } from '@/stores/project'

const router = useRouter()
const store = useProject()
const known = useKnown()
const library = useLibrary()

const title = computed(() => store.project?.title ?? 'Проєкт')

// «Вивчено» = відомі / (відомі + теми, що залишились у шляху).
const learned = computed(() => {
  const road = store.roadmap
  if (!road) return null
  const k = known.set.size
  const left = new Set(road.stages.flatMap((s) => s.sphere_ids).filter((id) => !known.set.has(id)))
  const total = k + left.size
  return total ? Math.round((100 * k) / total) : 0
})

const pace = computed(() => {
  const h = store.plan?.hours_per_week
  return h ? `${h} год/тиж` : null
})

// ── Назва ──
const editing = ref(false)
const draft = ref('')
const renameError = ref('')
const input = ref<HTMLInputElement | null>(null)

async function startRename() {
  draft.value = title.value
  renameError.value = ''
  editing.value = true
  await nextTick()
  input.value?.select()
}

async function commitRename() {
  if (!editing.value) return
  editing.value = false
  const next = draft.value.trim()
  const id = store.projectId
  if (!id || !next || next === title.value) return
  try {
    const fresh = await api.projects.rename(id, next)
    if (store.projectId === id) store.project = fresh
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    renameError.value = e.message
  }
}

// ── Меню й шторки ──
type Panel = 'goal' | 'prefs' | 'delete' | null
const menuOpen = ref(false)
const panel = ref<Panel>(null)
const busy = ref(false)
const panelError = ref('')
const goalDraft = ref('')

// Меню й діалог видалення закриваються на Esc і клік поза ними.
function onDocKey(e: KeyboardEvent) {
  if (e.key !== 'Escape') return
  if (panel.value === 'delete') panel.value = null
  else if (menuOpen.value) menuOpen.value = false
}
function onDocClick(e: MouseEvent) {
  if (menuOpen.value && !(e.target as Element).closest('.ph-menu')) menuOpen.value = false
}
onMounted(() => {
  document.addEventListener('keydown', onDocKey)
  document.addEventListener('click', onDocClick)
})
onBeforeUnmount(() => {
  document.removeEventListener('keydown', onDocKey)
  document.removeEventListener('click', onDocClick)
})

function openPanel(p: Exclude<Panel, null>) {
  menuOpen.value = false
  panelError.value = ''
  if (p === 'goal') goalDraft.value = store.plan?.goal ?? ''
  panel.value = p
}

async function submitGoal() {
  busy.value = true
  try {
    await store.submitGoal(goalDraft.value.trim())
    if (!store.goalError) panel.value = null
  } finally {
    busy.value = false
  }
}

async function savePrefs(patch: Parameters<typeof store.savePrefs>[0]) {
  busy.value = true
  panelError.value = ''
  try {
    await store.savePrefs(patch)
    await store.loadRoadmap()
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    panelError.value = e.message
  } finally {
    busy.value = false
  }
}

async function removeProject() {
  const id = store.projectId
  if (!id) return
  busy.value = true
  panelError.value = ''
  try {
    await library.remove(id)
    panel.value = null
    await router.push('/')
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    panelError.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <header class="ph" data-test="project-header">
    <div class="ph-book">
      <RouterLink class="e-icon" to="/" aria-label="До бібліотеки"><Icon name="back" /></RouterLink>
      <input
        v-if="editing"
        ref="input"
        v-model="draft"
        class="ph-input"
        maxlength="200"
        aria-label="Назва проєкту"
        data-test="title-input"
        @keydown.enter.prevent="commitRename"
        @keydown.esc.prevent.stop="editing = false"
        @blur="commitRename"
      />
      <button v-else class="ph-title" type="button" data-test="title" @click="startRename">
        {{ title }}
      </button>
    </div>

    <TabBar v-if="store.projectId" :project-id="store.projectId" />

    <div class="ph-side">
      <div v-if="learned !== null" class="ph-stat" data-test="stat">
        <span>
          вивчено <b>{{ learned }}%</b>
          <template v-if="store.roadmap?.total_minutes != null">
            · {{ minutesText(store.roadmap.total_minutes) }}
          </template>
          <template v-if="pace"> · {{ pace }}</template>
        </span>
        <div
          class="e-track"
          role="progressbar"
          aria-label="Вивчено"
          aria-valuemin="0"
          aria-valuemax="100"
          :aria-valuenow="learned"
        >
          <i :style="{ width: `${learned}%` }" />
        </div>
      </div>
      <div class="ph-menu">
        <button
          class="e-icon"
          type="button"
          aria-label="Дії з проєктом"
          :aria-expanded="menuOpen"
          data-test="menu"
          @click="menuOpen = !menuOpen"
        >
          <Icon name="more" />
        </button>
        <div v-if="menuOpen" class="ph-pop" role="menu" data-test="menu-list">
          <button role="menuitem" type="button" data-test="menu-goal" @click="openPanel('goal')">
            Змінити ціль
          </button>
          <button role="menuitem" type="button" data-test="menu-prefs" @click="openPanel('prefs')">
            Темп і термін
          </button>
          <button
            role="menuitem"
            class="danger"
            type="button"
            data-test="menu-delete"
            @click="openPanel('delete')"
          >
            Видалити проєкт
          </button>
        </div>
      </div>
    </div>
    <p v-if="renameError" class="ph-err" role="alert">{{ renameError }}</p>

    <Sheet v-if="panel === 'goal'" label="Змінити ціль" @close="panel = null">
      <div class="ph-panel" data-test="goal-sheet">
        <h2>Змінити ціль</h2>
        <GoalForm v-model="goalDraft" :busy="busy" :error="store.goalError" @submit="submitGoal" />
      </div>
    </Sheet>
    <Sheet v-if="panel === 'prefs'" label="Темп і термін" @close="panel = null">
      <div class="ph-panel" data-test="prefs-sheet">
        <BaseQuestions
          :project-id="store.projectId ?? ''"
          :plan="store.plan"
          :saving="busy"
          :error="panelError"
          mode="prefs"
          @save="savePrefs"
        />
      </div>
    </Sheet>

    <div
      v-if="panel === 'delete'"
      class="pv-dlg"
      role="dialog"
      aria-modal="true"
      aria-labelledby="del-title"
      data-test="delete-dialog"
      @click.self="panel = null"
    >
      <div class="pv-dlg-card">
        <h2 id="del-title">Видалити проєкт «{{ title }}»?</h2>
        <p>Прогрес навчання буде втрачено.</p>
        <p v-if="panelError" class="pv-err" role="alert">{{ panelError }}</p>
        <div class="pv-dlg-actions">
          <button
            class="e-btn sm"
            type="button"
            :disabled="busy"
            data-test="delete-confirm"
            @click="removeProject"
          >
            Видалити
          </button>
          <button class="e-link" type="button" :disabled="busy" @click="panel = null">
            Скасувати
          </button>
        </div>
      </div>
    </div>
  </header>
</template>

<style>
.ph {
  position: relative;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto minmax(0, 1fr);
  align-items: center;
  gap: 12px;
  min-height: 64px;
  padding: 0 16px;
  border-bottom: 1px solid var(--e-line);
}
.ph-book {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
}
.ph-title {
  min-height: 44px;
  min-width: 0;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  font: 600 17px/1.2 var(--e-serif);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.ph-input {
  min-height: 44px;
  width: 100%;
  min-width: 0;
  padding: 0 10px;
  border: 0;
  border-radius: 10px;
  background: var(--e-card);
  box-shadow: 0 0 0 2px var(--e-acc);
  color: var(--e-ink);
  font: 600 17px/1.2 var(--e-serif);
}
.ph-side {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  min-width: 0;
}
.ph-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
  min-width: 120px;
  font-size: 13px;
  color: var(--e-ink-2);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.ph-stat b {
  color: var(--e-ink);
}
.ph-stat .e-track {
  height: 4px;
}
.ph-menu {
  position: relative;
}
.ph-pop {
  position: absolute;
  z-index: 12;
  top: 100%;
  right: 0;
  min-width: 200px;
  padding: 6px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
}
.ph-pop button {
  display: block;
  width: 100%;
  min-height: 44px;
  padding: 0 14px;
  border: 0;
  border-radius: 10px;
  background: none;
  color: inherit;
  text-align: left;
  font-size: 15px;
}
.ph-pop button:active {
  background: var(--e-line);
}
.ph-pop .danger {
  color: var(--e-err);
}
.ph-err {
  grid-column: 1 / -1;
  margin: 0 0 8px;
  color: var(--e-err);
  font-size: 14px;
}
.ph-panel h2 {
  font: 600 22px/1.25 var(--e-serif);
  margin: 6px 0 14px;
}
.ph-panel .bq {
  padding: 8px 0 0;
}
@media (max-width: 899px) {
  .ph {
    grid-template-columns: 1fr auto;
  }
  .ph-side {
    grid-column: 1 / -1;
    grid-row: 2;
    justify-content: space-between;
    padding-bottom: 8px;
  }
  .ph-stat {
    flex: 1;
  }
}
</style>

<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { BookProfile, Project, UploadProfile } from '@/api/types'
import BookReady from '@/components/processing/BookReady.vue'
import OnboardingFlow from '@/components/processing/OnboardingFlow.vue'
import ProgressAside from '@/components/processing/ProgressAside.vue'
import ProjectHeader from '@/components/project/ProjectHeader.vue'
import Sheet from '@/components/Sheet.vue'
import Toast from '@/components/Toast.vue'
import TopicSheet from '@/components/TopicSheet.vue'
import UploadOverlay from '@/components/UploadOverlay.vue'
import Icon from '@/components/ui/Icon.vue'
import { getBefore } from '@/lib/drafts'
import { usePortrait } from '@/lib/orientation'
import { useLibrary } from '@/stores/library'
import { useProject } from '@/stores/project'

const route = useRoute()
const router = useRouter()
const store = useProject()
const library = useLibrary()

const loadError = ref('')
const actionError = ref('')
const uploading = ref(false)
const uploadProfile = ref<UploadProfile>('auto')
/** Старий проєкт, який після повторного завантаження пропонуємо видалити. */
const reuploadOf = ref<string | null>(null)
const swap = ref<{ oldId: string; created: Project } | null>(null)
const swapBusy = ref(false)
const swapError = ref('')

const id = computed(() => String(route.params.id))

async function load() {
  loadError.value = ''
  try {
    await store.open(id.value)
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : 'Не вдалося відкрити проєкт'
  }
}

watch(id, load, { immediate: true })
onBeforeUnmount(() => store.close())

watch(
  () => store.screen,
  (screen) => {
    if (screen === 'ready' && !store.roadmap) void store.loadRoadmap().catch(() => {})
    if (screen === 'ready' && !store.graph) void store.loadGraph().catch(() => {})
  },
  { immediate: true },
)

const project = computed(() => store.project)
/**
 * Панель прогресу: під час обробки, а якщо учень бачив обробку — і після неї, доки триває
 * потік карток (ціль чи тест). Інакше колонка зникала б під пальцем посеред картки.
 */
const showAside = computed(() => store.screen === 'processing' || store.watched)

// ── Вкладки: дані шляху й шторка теми (`?topic=`) ──
const portrait = usePortrait()
const tabsError = ref('')
const topicId = computed(() =>
  store.screen === 'tabs' && typeof route.query.topic === 'string' ? route.query.topic : null,
)

async function loadTabsData() {
  tabsError.value = ''
  try {
    await Promise.all([
      store.roadmap ? null : store.loadRoadmap(),
      store.graph ? null : store.loadGraph(),
      typeof route.query.skill === 'string' && !store.skills ? store.loadSkills() : null,
    ])
  } catch (e) {
    tabsError.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити шлях'
  }
}

watch(
  () => [store.screen, route.query.skill],
  () => {
    if (store.screen === 'tabs') void loadTabsData()
  },
  { immediate: true },
)

function openTopic(sphereId: string) {
  void router.push({ query: { ...route.query, topic: sphereId } })
}

function closeTopic() {
  const query = { ...route.query }
  delete query.topic
  void router.replace({ query })
}

async function retry() {
  actionError.value = ''
  try {
    await store.retry()
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    actionError.value = e.message
  }
}

function reuploadAgain() {
  uploadProfile.value = 'auto'
  reuploadOf.value = null
  uploading.value = true
}

/** «Це не так»: профіль перемикається на протилежний. Файл книги не зберігається, тож просимо його знову. */
async function wrongProfile() {
  const current = project.value?.book.profile
  if (!current) return
  const other: BookProfile = current === 'default' ? 'humanities' : 'default'
  actionError.value = ''
  try {
    await api.projects.reprocess(id.value, other)
    await store.open(id.value)
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    if (e.code === 'reupload_required') {
      uploadProfile.value = other
      reuploadOf.value = id.value
      uploading.value = true
    } else {
      actionError.value = e.message
    }
  }
}

async function onCreated(created: Project) {
  uploading.value = false
  if (reuploadOf.value) swap.value = { oldId: reuploadOf.value, created }
  else await router.push(`/projects/${created.id}`)
  reuploadOf.value = null
}

async function finishSwap(removeOld: boolean) {
  const current = swap.value
  if (!current) return
  swapError.value = ''
  if (removeOld) {
    swapBusy.value = true
    try {
      await library.remove(current.oldId)
    } catch (e) {
      swapBusy.value = false
      if (!(e instanceof ApiError)) throw e
      swapError.value = e.message
      return
    }
    swapBusy.value = false
  }
  swap.value = null
  await router.push(`/projects/${current.created.id}`)
}

function openPath() {
  store.dismissReady()
}
</script>

<template>
  <div class="pv" data-test="project">
    <ProjectHeader v-if="store.screen === 'tabs'" />
    <header v-else class="c-top">
      <RouterLink class="e-icon" to="/" aria-label="До бібліотеки"><Icon name="back" /></RouterLink>
      <b class="c-brand">{{ project?.title ?? 'Проєкт' }}</b>
    </header>

    <main class="pv-main" :class="{ 'sheet-on': topicId && !portrait }">
      <div v-if="loadError" class="pv-msg" role="alert" data-test="load-error">
        <h2>Не вдалося відкрити проєкт</h2>
        <p>{{ loadError }}</p>
        <button class="e-btn" type="button" @click="load">Повторити</button>
      </div>

      <div
        v-else-if="store.settleError && !store.loaded"
        class="pv-msg"
        role="alert"
        data-test="settle-error"
      >
        <h2>Не вдалося завантажити план</h2>
        <p>{{ store.settleError }}</p>
        <button class="e-btn" type="button" data-test="settle-retry" @click="store.retrySettle">
          Повторити
        </button>
      </div>

      <p v-else-if="!store.loaded" class="pv-msg" role="status">Завантажую…</p>

      <section v-else-if="store.screen === 'failed' && project" class="pv-msg" data-test="failed">
        <h2>Не вдалося обробити книгу</h2>
        <p>
          {{
            store.progress?.error?.message ?? 'Під час обробки сталася помилка. Спробуйте ще раз.'
          }}
        </p>
        <p v-if="actionError" class="pv-err" role="alert">{{ actionError }}</p>
        <button
          v-if="store.progress?.error?.retryable ?? true"
          class="e-btn"
          type="button"
          data-test="retry"
          @click="retry"
        >
          Спробувати ще раз
        </button>
        <button v-else class="e-btn" type="button" data-test="reupload" @click="reuploadAgain">
          Завантажити книгу знову
        </button>
      </section>

      <!-- Один екземпляр потоку на processing/goal/quiz: стан картки не губиться, коли книга дообробилась. -->
      <div
        v-else-if="['processing', 'goal', 'quiz'].includes(store.screen) && project"
        :class="{ 'pv-run': showAside, portrait }"
      >
        <OnboardingFlow />
        <ProgressAside
          v-if="showAside"
          :project="project"
          :progress="store.progress"
          :eta="store.etaText"
          @wrong-profile="wrongProfile"
        />
      </div>

      <BookReady
        v-else-if="store.screen === 'ready' && project"
        :project="project"
        :roadmap="store.roadmap"
        :counts="store.progress?.counts"
        :spheres="store.graph?.spheres.length ?? null"
        :before="getBefore(project.id)"
        :hours-per-week="store.plan?.hours_per_week ?? null"
        @open="openPath"
        @library="router.push('/')"
      />

      <section v-else-if="store.screen === 'tabs'" class="pv-tabs" data-test="project-tabs">
        <div v-if="tabsError" class="pv-banner" role="alert" data-test="tabs-error">
          <span>{{ tabsError }}</span>
          <button class="e-link" type="button" data-test="tabs-retry" @click="loadTabsData">
            Повторити
          </button>
        </div>
        <RouterView />
      </section>
    </main>

    <Sheet v-if="topicId" label="Тема" @close="closeTopic">
      <TopicSheet :key="topicId" :sphere-id="topicId" @select="openTopic" />
    </Sheet>
    <Toast />

    <UploadOverlay
      v-if="uploading"
      :profile="uploadProfile === 'auto' ? undefined : uploadProfile"
      @close="uploading = false"
      @created="onCreated"
    />

    <div
      v-if="swap"
      class="pv-dlg"
      role="dialog"
      aria-modal="true"
      aria-labelledby="swap-title"
      data-test="swap"
    >
      <div class="pv-dlg-card">
        <h2 id="swap-title">Видалити старий проєкт?</h2>
        <p>
          Книгу завантажено знову з іншим профілем. Старий проєкт можна видалити, щоб він не
          дублювався в бібліотеці. Цю дію не можна скасувати.
        </p>
        <p v-if="swapError" class="pv-err" role="alert">{{ swapError }}</p>
        <div class="pv-dlg-actions">
          <button
            class="e-btn sm"
            type="button"
            :disabled="swapBusy"
            data-test="swap-delete"
            @click="finishSwap(true)"
          >
            Видалити
          </button>
          <button
            class="e-link"
            type="button"
            :disabled="swapBusy"
            data-test="swap-keep"
            @click="finishSwap(false)"
          >
            Залишити обидва
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style>
.pv {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.pv-main {
  flex: 1;
  min-height: 0;
  overflow: auto;
  transition: padding-right 0.25s var(--e-ease);
}
.pv-tabs {
  height: 100%;
}
.pv-main.sheet-on {
  padding-right: 444px;
}
/* Альбомна: картка ліворуч, прогрес — права колонка ≈ 1/3; книжкова — смуга над карткою. */
.pv-run {
  display: grid;
  grid-template-columns: 2fr 1fr;
  min-height: 100%;
}
.pv-run > .pr-side {
  border-left: 1px solid var(--e-line);
  align-self: start;
}
.pv-run.portrait {
  grid-template-columns: 1fr;
  grid-template-rows: auto 1fr;
}
.pv-run.portrait > .pr-side {
  order: -1;
  border-left: 0;
  border-bottom: 1px solid var(--e-line);
}
.pv-msg {
  max-width: 560px;
  margin: 0 auto;
  padding: 56px 24px;
}
.pv-msg h2 {
  font: 600 28px/1.2 var(--e-serif);
  margin: 0 0 10px;
}
.pv-err {
  color: var(--e-err);
  margin: 0 0 12px;
}
.pv-banner {
  display: flex;
  align-items: center;
  gap: 12px;
  margin: 16px 24px 0;
  padding: 10px 16px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-err);
  color: var(--e-err);
}
.pv-banner span {
  flex: 1;
}
.pv-dlg {
  position: fixed;
  inset: 0;
  z-index: 30;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(0, 0, 0, 0.45);
}
.pv-dlg-card {
  max-width: 440px;
  padding: 24px;
  border-radius: 20px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
}
.pv-dlg-card h2 {
  font: 600 22px/1.25 var(--e-serif);
  margin: 0 0 10px;
}
.pv-dlg-actions {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}
</style>

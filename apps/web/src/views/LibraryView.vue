<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ApiError } from '@/api/client'
import type { Project, RunProgress } from '@/api/types'
import BookCover from '@/components/BookCover.vue'
import ContinueCard from '@/components/ContinueCard.vue'
import UploadOverlay from '@/components/UploadOverlay.vue'
import Icon from '@/components/ui/Icon.vue'
import { etaText } from '@/progress/steps'
import { useAuth } from '@/stores/auth'
import { isFinished, lastProjectId, useLibrary } from '@/stores/library'

const auth = useAuth()
const library = useLibrary()
const router = useRouter()

const uploading = ref(false)
const loadError = ref('')
const now = ref(Date.now())
const timer = setInterval(() => (now.value = Date.now()), 1000)

const continueProject = computed<Project | null>(() => {
  const list = library.projects
  return list.find((p) => p.id === lastProjectId()) ?? list[0] ?? null
})

function progressOf(p: Project): RunProgress | null {
  return Object.keys(p.book.progress).length ? (p.book.progress as RunProgress) : null
}

function fraction(p: Project): number {
  const pr = progressOf(p)
  if (!pr?.step_count) return 0
  return Math.min(1, (pr.steps_done ?? 0) / pr.step_count)
}

function subtitle(p: Project): string {
  if (p.book.status === 'failed') return 'Помилка обробки'
  if (p.book.status === 'done') return p.plan.has_roadmap ? 'Шлях складено' : 'Книга готова'
  const pr = progressOf(p)
  const eta = pr ? etaText(pr, now.value) : ''
  const state = pr?.status === 'pending' ? 'У черзі' : 'Обробляється'
  return eta ? `${state}, ${eta}` : state
}

async function logout() {
  try {
    await auth.logout()
  } catch {
    // Сесія могла вже завершитись: у будь-якому разі йдемо на вхід.
  } finally {
    await router.push('/login')
  }
}

async function onCreated(project: Project) {
  uploading.value = false
  await router.push(`/projects/${project.id}`)
}

async function reload() {
  loadError.value = ''
  try {
    await library.load()
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити книги'
  }
}

onMounted(reload)
onUnmounted(() => {
  clearInterval(timer)
  library.unwatchAll()
})
</script>

<template>
  <div class="lib" data-test="library">
    <header class="c-top">
      <b class="c-brand">Adaptive Learning</b>
      <button class="e-btn sm" type="button" data-test="add" @click="uploading = true">
        <Icon name="upload" />Додати книгу
      </button>
      <span class="c-user" data-test="user">{{ auth.user?.email }}</span>
      <button class="e-link" type="button" data-test="logout" @click="logout">Вийти</button>
    </header>

    <main class="c-wrap">
      <h1>Мої книги</h1>

      <div v-if="loadError" class="c-empty" role="alert">
        <h3>Не вдалося завантажити книги</h3>
        <p>{{ loadError }}</p>
        <button class="e-btn" type="button" @click="reload">Повторити</button>
      </div>

      <template v-else-if="library.loaded && !library.projects.length">
        <div class="c-empty" data-test="empty">
          <h3>Почніть із книги</h3>
          <p>
            Завантажте підручник. Ми розкладемо його на теми й складемо ваш шлях від простого до
            складного.
          </p>
          <button class="e-btn" type="button" @click="uploading = true">Додати книгу</button>
        </div>
      </template>

      <template v-else-if="library.loaded">
        <ContinueCard v-if="continueProject" :key="continueProject.id" :project="continueProject" />
        <h2>Усі книги</h2>
        <div class="c-grid">
          <RouterLink
            v-for="p in library.projects"
            :key="p.id"
            class="c-card"
            :to="`/projects/${p.id}`"
            data-test="card"
          >
            <BookCover :id="p.id" :title="p.title" />
            <span class="t">
              <b>{{ p.title }}</b>
              <span v-if="!isFinished(p)" class="e-track">
                <i :style="{ width: `${Math.round(fraction(p) * 100)}%` }" />
              </span>
              <small :class="{ err: p.book.status === 'failed' }">{{ subtitle(p) }}</small>
            </span>
          </RouterLink>
          <button class="c-card c-add" type="button" @click="uploading = true">
            <Icon name="upload" />Додати книгу
          </button>
        </div>
      </template>
    </main>

    <UploadOverlay v-if="uploading" @close="uploading = false" @created="onCreated" />
  </div>
</template>

<style>
.lib {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.c-top {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 64px;
  padding: 0 16px 0 24px;
  border-bottom: 1px solid var(--e-line);
}
.c-brand {
  font: 600 17px var(--e-serif);
  flex: 1;
  white-space: nowrap;
}
.c-top .e-btn {
  white-space: nowrap;
}
.c-user {
  color: var(--e-ink-2);
  font-size: 14px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 28ch;
}
.c-wrap {
  max-width: 1040px;
  margin: 0 auto;
  padding: 32px 24px 96px;
}
.c-wrap > h1 {
  font: 600 34px/1.15 var(--e-serif);
  letter-spacing: -0.015em;
  margin: 0 0 24px;
}
.c-wrap > h2 {
  font: 600 20px/1.3 var(--e-serif);
  margin: 40px 0 14px;
}
.c-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(min(300px, 100%), 1fr));
  gap: 16px;
}
.c-card {
  display: flex;
  gap: 18px;
  align-items: center;
  min-height: 132px;
  padding: 18px;
  border-radius: 18px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
  text-decoration: none;
  color: inherit;
  border: 0;
  text-align: left;
  width: 100%;
  min-width: 0;
}
.c-card:active {
  transform: scale(0.99);
}
.c-card .t {
  flex: 1;
  min-width: 0;
}
.c-card b {
  display: -webkit-box;
  -webkit-line-clamp: 3;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  font: 600 17px/1.3 var(--e-serif);
  margin-bottom: 10px;
}
.c-card .e-track {
  height: 4px;
  margin-bottom: 8px;
}
.c-card small {
  color: var(--e-ink-2);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.c-card small.err {
  color: var(--e-err);
}
.c-add {
  justify-content: center;
  flex-direction: column;
  gap: 8px;
  background: none;
  box-shadow: none;
  border: 1.5px dashed var(--e-line-2);
  color: var(--e-ink-2);
  font-weight: 500;
}
.c-add .e-svg {
  width: 28px;
  height: 28px;
}
.c-empty {
  text-align: center;
  padding: 56px 24px;
  border-radius: 22px;
  border: 1.5px dashed var(--e-line-2);
}
.c-empty h3 {
  font: 600 24px var(--e-serif);
  margin: 0 0 8px;
}
.c-empty p {
  color: var(--e-ink-2);
  margin: 0 auto 20px;
  max-width: 44ch;
}
/* Вузький телефон: пошта й кнопка шапки не вміщаються; додати книгу можна карткою в сітці. */
@media (max-width: 520px) {
  .c-user,
  .c-top [data-test='add'] {
    display: none;
  }
}
@media (max-width: 800px) {
  .c-hero {
    grid-template-columns: minmax(0, 1fr);
    justify-items: start;
  }
}
</style>

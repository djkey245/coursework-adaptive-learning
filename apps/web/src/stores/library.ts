/** Стор бібліотеки: список проєктів, завантаження книги, живий прогрес обробки. */
import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '@/api/endpoints'
import type { Project, RunProgress, UploadProfile } from '@/api/types'
import { applyProgress } from '@/progress/steps'
import { subscribeProject } from '@/realtime/echo'

const LAST_KEY = 'al:last-project'

export function lastProjectId(): string | null {
  try {
    return localStorage.getItem(LAST_KEY)
  } catch {
    return null
  }
}

/** Запам'ятовує проєкт для картки «Продовжити» (викликається зі сторінки проєкту). */
export function rememberLastProject(id: string): void {
  try {
    localStorage.setItem(LAST_KEY, id)
  } catch {
    // Сховище недоступне: «Продовжити» просто покаже останній проєкт зі списку.
  }
}

export function isFinished(p: Project): boolean {
  return p.book.status === 'done' || p.book.status === 'failed'
}

export const useLibrary = defineStore('library', () => {
  const projects = ref<Project[]>([])
  const loaded = ref(false)
  const subscriptions = new Map<string, () => void>()
  /** Збільшується при `unwatchAll`: застарілий `load()` не підписується. */
  let generation = 0

  function onProgress(id: string, next: RunProgress) {
    const project = projects.value.find((p) => p.id === id)
    if (!project) return
    const cur = Object.keys(project.book.progress).length
      ? (project.book.progress as RunProgress)
      : null
    const merged = applyProgress(cur, next)
    if (merged === cur) return
    project.book.progress = merged
    if (merged.status === 'done' || merged.status === 'failed') {
      project.book.status = merged.status
      unwatch(id)
      void refresh(id)
    }
  }

  async function refresh(id: string) {
    try {
      const fresh = await api.projects.get(id)
      const i = projects.value.findIndex((p) => p.id === id)
      if (i >= 0) projects.value[i] = fresh
    } catch {
      // Стан уже оновлено подією; наступне відкриття бібліотеки перечитає список.
    }
  }

  function watch(project: Project) {
    if (isFinished(project) || subscriptions.has(project.id)) return
    subscriptions.set(
      project.id,
      subscribeProject(project.id, (p) => onProgress(project.id, p)),
    )
  }

  function unwatch(id: string) {
    subscriptions.get(id)?.()
    subscriptions.delete(id)
  }

  /** Відписка від усіх каналів (при виході з бібліотеки). */
  function unwatchAll() {
    generation++
    for (const id of [...subscriptions.keys()]) unwatch(id)
  }

  async function load() {
    const gen = generation
    const list = await api.projects.list()
    if (gen !== generation) return
    projects.value = list
    loaded.value = true
    for (const id of [...subscriptions.keys()]) {
      const p = list.find((x) => x.id === id)
      if (!p || isFinished(p)) unwatch(id)
    }
    list.forEach(watch)
  }

  async function upload(
    file: File,
    opts: { title?: string; profile?: UploadProfile },
    onSent: (sent: number, total: number) => void,
  ): Promise<Project> {
    const project = await api.projects.create(file, opts, onSent)
    projects.value = [project, ...projects.value.filter((p) => p.id !== project.id)]
    watch(project)
    return project
  }

  async function remove(id: string) {
    await api.projects.remove(id)
    unwatch(id)
    projects.value = projects.value.filter((p) => p.id !== id)
  }

  return { projects, loaded, load, upload, remove, unwatchAll }
})

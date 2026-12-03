/** Відмітки «вже знаю»: оптимістичний стан, послідовна черга запитів, перечитування роадмапу після черги. */
import { defineStore } from 'pinia'
import { computed, ref, watch } from 'vue'
import { api } from '@/api/endpoints'
import { useProject } from './project'
import { useToast } from './toast'

export const useKnown = defineStore('known', () => {
  const project = useProject()
  const toast = useToast()

  /** Стан на час, поки в черзі є запити; далі істина — `plan.overrides.known`. */
  const optimistic = ref<Set<string> | null>(null)
  const set = computed(() => optimistic.value ?? new Set(project.plan?.overrides.known ?? []))

  // Оптимістичний стан належить одному проєкту.
  watch(
    () => project.projectId,
    () => {
      optimistic.value = null
    },
  )

  let tail: Promise<void> = Promise.resolve()
  let pending = 0

  /**
   * Відмітка для проєкту `projectId` (за замовчуванням — поточного).
   * Якщо проєкт уже змінився, нічого не робить: стан і запити належать іншому проєкту.
   */
  function mark(
    ids: string[],
    known: boolean,
    projectId: string | null = project.projectId,
  ): Promise<void> {
    if (!projectId || !ids.length || project.projectId !== projectId) return Promise.resolve()
    const before = new Set(set.value)
    const next = new Set(before)
    for (const id of ids) {
      if (known) next.add(id)
      else next.delete(id)
    }
    optimistic.value = next
    pending++

    const run = tail.then(async () => {
      try {
        const res = await api.plan.known(projectId, ids, known)
        if (project.projectId === projectId && project.plan) {
          project.plan = { ...project.plan, overrides: res.overrides }
        }
      } catch {
        if (project.projectId === projectId) {
          const current = new Set(optimistic.value ?? [])
          for (const id of ids) {
            if (before.has(id)) current.add(id)
            else current.delete(id)
          }
          optimistic.value = current
          toast.show('Не вдалося зберегти відмітку')
        }
      }
    })
    tail = run.then(async () => {
      if (--pending > 0) return
      if (project.projectId === projectId) {
        try {
          await project.loadRoadmap()
        } catch {
          toast.show('Не вдалося оновити шлях')
        }
      }
      // Нових запитів не було під час перечитування → істина знову на сервері.
      if (pending === 0) optimistic.value = null
    })
    return tail
  }

  /** Відмітка з тостом і «Скасувати» (повертає лише ті теми, що справді змінилися). */
  function markWithUndo(ids: string[], known: boolean): Promise<void> {
    const projectId = project.projectId
    const changed = ids.filter((id) => set.value.has(id) !== known)
    if (!projectId || !changed.length) return Promise.resolve()
    const done = mark(ids, known, projectId)
    toast.show(known ? 'Позначено як знайоме' : 'Відмітку знято', {
      label: 'Скасувати',
      // Тост глобальний: скасування стосується лише проєкту, де ставили відмітку.
      run: () => void mark(changed, !known, projectId),
    })
    return done
  }

  return { set, mark, markWithUndo }
})

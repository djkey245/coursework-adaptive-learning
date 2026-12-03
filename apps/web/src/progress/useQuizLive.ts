/** Живий стан тесту рівня: подія `.quiz` і наздоганяння після перепідключення та повернення вкладки. */
import { onScopeDispose, watch, type Ref } from 'vue'
import type { QuizView } from '@/api/types'
import { onReconnect, subscribeQuiz } from '@/realtime/echo'

export function useQuizLive(
  projectId: Ref<string | null>,
  accept: (id: string, q: QuizView) => void,
  refetch: () => Promise<void>,
) {
  async function catchUp() {
    try {
      await refetch()
    } catch {
      // Наступна подія або наступне перепідключення все одно наздоженуть стан.
    }
  }
  let unsubscribe: (() => void) | null = null
  const stopReconnect = onReconnect(() => void catchUp())
  const onVisible = () => {
    if (document.visibilityState === 'visible') void catchUp()
  }
  document.addEventListener('visibilitychange', onVisible)

  watch(
    projectId,
    (id) => {
      unsubscribe?.()
      // Запізніла подія колишнього проєкту не має потрапити в стан поточного.
      unsubscribe = id ? subscribeQuiz(id, (q) => accept(id, q)) : null
    },
    { immediate: true },
  )

  onScopeDispose(() => {
    unsubscribe?.()
    stopReconnect()
    document.removeEventListener('visibilitychange', onVisible)
  })
}

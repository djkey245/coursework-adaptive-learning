/** Композабли прогресу обробки: живий стан проєкту й локальний відлік ETA. */
import { computed, onScopeDispose, ref, watch, type Ref } from 'vue'
import type { RunProgress } from '@/api/types'
import { onReconnect, subscribeProject } from '@/realtime/echo'
import { applyProgress, etaText, secondsLeft, smoothEta } from './steps'

/**
 * Локальний тік раз на секунду: підпис ETA оновлюється між подіями від `at` останньої події.
 * Дрібні стрибки оцінки вгору (≤15 %) між подіями гасяться (`smoothEta`); `startedAt` дає
 * «минуло …», коли оцінки ще немає.
 */
export function useCountdown(p: Ref<RunProgress | null>, startedAt?: Ref<string | null>) {
  const now = ref(Date.now())
  const timer = setInterval(() => (now.value = Date.now()), 1000)
  onScopeDispose(() => clearInterval(timer))

  /** Подія для підпису: з урахуванням згладжування відносно того, що учень бачив до неї. */
  const shown = ref<RunProgress | null>(p.value)
  watch(
    p,
    (next) => {
      const prev = shown.value
      if (next && prev && next.run_id === prev.run_id && next.eta) {
        const nextLeft = secondsLeft(next, Date.now())
        const prevLeft = secondsLeft(prev, Date.now())
        if (nextLeft !== null && prevLeft !== null && prevLeft > 0) {
          const kept = smoothEta(prevLeft, nextLeft)
          if (kept !== nextLeft) {
            shown.value = {
              ...next,
              at: new Date().toISOString(),
              eta: { ...next.eta, seconds_left: kept },
            }
            return
          }
        }
      }
      shown.value = next
    },
    { flush: 'sync' },
  )
  const text = computed(() =>
    shown.value ? etaText(shown.value, now.value, startedAt?.value ?? null) : '',
  )
  return { now, text }
}

/**
 * Живий прогрес проєкту: підписка на канал, відсів застарілих подій, довантаження
 * (`refetch`) після перепідключення Echo й повернення вкладки у фокус.
 */
export function useProgress(
  projectId: Ref<string | null>,
  initial: Ref<RunProgress | null>,
  refetch: () => Promise<RunProgress | null>,
  /** Початок обробки (`created_at` проєкту); без нього — час першої отриманої події. */
  createdAt?: Ref<string | null>,
) {
  const progress = ref<RunProgress | null>(initial.value)
  const firstSeen = ref<string | null>(initial.value?.at ?? null)
  const startedAt = computed(() => createdAt?.value ?? firstSeen.value)

  function accept(next: RunProgress | null) {
    if (!next) return
    firstSeen.value ??= next.at
    progress.value = applyProgress(progress.value, next)
  }
  async function catchUp() {
    try {
      accept(await refetch())
    } catch {
      // Наступна подія або наступне перепідключення все одно наздоженуть стан.
    }
  }
  watch(initial, accept)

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
      unsubscribe = id ? subscribeProject(id, accept) : null
    },
    { immediate: true },
  )

  onScopeDispose(() => {
    unsubscribe?.()
    stopReconnect()
    document.removeEventListener('visibilitychange', onVisible)
  })

  return { progress, countdown: useCountdown(progress, startedAt) }
}

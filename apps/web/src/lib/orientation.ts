import { onBeforeUnmount, ref, type Ref } from 'vue'

/** Реактивний стан «портретна орієнтація»; без `matchMedia` (jsdom) — альбомна. */
export function usePortrait(): Ref<boolean> {
  const portrait = ref(false)
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return portrait
  const mq = window.matchMedia('(orientation: portrait)')
  portrait.value = mq.matches
  const onChange = (e: MediaQueryListEvent) => {
    portrait.value = e.matches
  }
  mq.addEventListener('change', onChange)
  onBeforeUnmount(() => mq.removeEventListener('change', onChange))
  return portrait
}

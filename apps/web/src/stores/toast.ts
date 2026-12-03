import { defineStore } from 'pinia'
import { ref } from 'vue'

export interface ToastAction {
  label: string
  run: () => void
}

export interface ToastState {
  id: number
  text: string
  action?: ToastAction
}

/** Один тост одночасно; новий замінює попередній. */
export const useToast = defineStore('toast', () => {
  const current = ref<ToastState | null>(null)
  let timer: ReturnType<typeof setTimeout> | undefined
  let seq = 0

  function hide() {
    clearTimeout(timer)
    current.value = null
  }

  function show(text: string, action?: ToastAction, ms = 6000) {
    clearTimeout(timer)
    current.value = { id: ++seq, text, action }
    timer = setTimeout(hide, ms)
  }

  return { current, show, hide }
})

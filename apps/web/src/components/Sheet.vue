<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '@/components/ui/Icon.vue'
import { usePortrait } from '@/lib/orientation'
import { sheetStack as stack } from '@/lib/sheets'

defineProps<{ label: string }>()
const emit = defineEmits<{ close: [] }>()

const portrait = usePortrait()
const root = ref<HTMLElement | null>(null)
const token = Symbol('sheet')
let opener: HTMLElement | null = null

function onKey(e: KeyboardEvent) {
  // Esc закриває лише верхню шторку.
  if (e.key === 'Escape' && stack[stack.length - 1] === token) emit('close')
}

onMounted(() => {
  stack.push(token)
  opener = document.activeElement instanceof HTMLElement ? document.activeElement : null
  document.addEventListener('keydown', onKey)
  root.value?.focus({ preventScroll: true })
})
onBeforeUnmount(() => {
  stack.splice(stack.indexOf(token), 1)
  document.removeEventListener('keydown', onKey)
  if (opener?.isConnected) opener.focus({ preventScroll: true })
})
</script>

<template>
  <div v-if="portrait" class="e-scrim" data-test="sheet-scrim" @click="emit('close')" />
  <aside
    ref="root"
    class="e-sheet"
    :class="{ portrait }"
    role="dialog"
    :aria-modal="portrait ? 'true' : undefined"
    :aria-label="label"
    tabindex="-1"
    data-test="sheet"
  >
    <div v-if="portrait" class="e-grab" />
    <button
      class="e-icon"
      type="button"
      aria-label="Закрити"
      data-test="sheet-close"
      @click="emit('close')"
    >
      <Icon name="close" />
    </button>
    <slot />
  </aside>
</template>

<style>
.e-sheet {
  position: fixed;
  z-index: 21;
  top: 12px;
  right: 12px;
  bottom: 12px;
  width: 420px;
  max-width: calc(100vw - 24px);
  background: var(--e-card);
  border-radius: 22px;
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  overflow: auto;
  overscroll-behavior: contain;
  padding: 20px 24px 28px;
  outline: none;
  animation: e-sheet-in 0.28s var(--e-ease);
}
.e-sheet.portrait {
  top: auto;
  left: 0;
  right: 0;
  bottom: 0;
  width: auto;
  max-width: none;
  max-height: 76%;
  border-radius: 22px 22px 0 0;
  padding-top: 8px;
  animation-name: e-sheet-up;
}
.e-grab {
  width: 40px;
  height: 5px;
  border-radius: 3px;
  background: var(--e-line-2);
  margin: 0 auto 10px;
}
.e-sheet > .e-icon {
  position: sticky;
  top: 0;
  float: right;
  margin: -8px -12px 0 8px;
  background: var(--e-card);
}
.e-scrim {
  position: fixed;
  inset: 0;
  z-index: 20;
  background: rgba(10, 12, 16, 0.28);
}
@keyframes e-sheet-in {
  from {
    transform: translateX(calc(100% + 24px));
  }
}
@keyframes e-sheet-up {
  from {
    transform: translateY(105%);
  }
}
@media (prefers-reduced-motion: reduce) {
  .e-sheet {
    animation: none;
  }
}
</style>

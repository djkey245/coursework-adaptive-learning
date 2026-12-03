<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import Icon from '@/components/ui/Icon.vue'
import { sheetStack as stack } from '@/lib/sheets'

/**
 * Модальне вікно поверх шторок: читалка й квіз. Esc закриває лише верхнє вікно (спільний стек
 * зі шторками), фокус повертається туди, звідки відкрили.
 */
withDefaults(defineProps<{ label: string; size?: 'md' | 'lg' }>(), { size: 'md' })
const emit = defineEmits<{ close: [] }>()

const root = ref<HTMLElement | null>(null)
const token = Symbol('modal')
let opener: HTMLElement | null = null

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && stack[stack.length - 1] === token) {
    e.stopPropagation()
    emit('close')
  }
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
  <Teleport to="body">
    <div class="md-wrap" data-test="modal-scrim" @click.self="emit('close')">
      <section
        ref="root"
        class="md"
        :class="size"
        role="dialog"
        aria-modal="true"
        :aria-label="label"
        tabindex="-1"
        data-test="modal"
      >
        <header class="md-top">
          <slot name="title"
            ><b>{{ label }}</b></slot
          >
          <button
            class="e-icon"
            type="button"
            aria-label="Закрити"
            data-test="modal-close"
            @click="emit('close')"
          >
            <Icon name="close" />
          </button>
        </header>
        <div class="md-body">
          <slot />
        </div>
        <footer v-if="$slots.foot" class="md-foot">
          <slot name="foot" />
        </footer>
      </section>
    </div>
  </Teleport>
</template>

<style>
.md-wrap {
  position: fixed;
  inset: 0;
  z-index: 40;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(8, 10, 14, 0.5);
  animation: md-fade 0.18s var(--e-ease);
}
.md {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 640px;
  max-height: calc(100dvh - 48px);
  border-radius: 24px;
  background: var(--e-card);
  box-shadow:
    var(--e-shadow),
    0 0 0 1px var(--e-line);
  outline: none;
  overflow: hidden;
  animation: md-in 0.22s var(--e-ease);
}
.md.lg {
  max-width: 980px;
  height: calc(100dvh - 48px);
}
.md-top {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 60px;
  padding: 8px 10px 8px 24px;
  border-bottom: 1px solid var(--e-line);
}
.md-top > :first-child {
  flex: 1;
  min-width: 0;
}
.md-top b {
  font: 600 17px/1.3 var(--e-serif);
}
.md-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
  padding: 24px;
}
.md-foot {
  padding: 12px 24px 16px;
  border-top: 1px solid var(--e-line);
}
@keyframes md-fade {
  from {
    opacity: 0;
  }
}
@keyframes md-in {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.985);
  }
}
@media (max-width: 640px) {
  .md-wrap {
    padding: 0;
    place-items: end stretch;
  }
  .md,
  .md.lg {
    max-height: 100dvh;
    height: auto;
    border-radius: 22px 22px 0 0;
  }
  .md.lg {
    height: 100dvh;
    border-radius: 0;
  }
}
@media (prefers-reduced-motion: reduce) {
  .md-wrap,
  .md {
    animation: none;
  }
}
</style>

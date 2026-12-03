<script setup lang="ts">
import { nextTick, ref } from 'vue'

const LENGTH = 6

defineProps<{ disabled?: boolean; invalid?: boolean }>()
const emit = defineEmits<{ complete: [code: string] }>()

const digits = ref<string[]>(Array(LENGTH).fill(''))
const fields = ref<HTMLInputElement[]>([])

function focusAt(i: number) {
  const el = fields.value[Math.max(0, Math.min(LENGTH - 1, i))]
  el?.focus()
  el?.select()
}

function syncDom() {
  fields.value.forEach((el, k) => (el.value = digits.value[k] ?? ''))
}

function emitIfComplete() {
  if (digits.value.every((d) => d !== '')) emit('complete', digits.value.join(''))
}

function onInput(i: number, e: Event) {
  const el = e.target as HTMLInputElement
  const typed = el.value.replace(/\D/g, '')
  if (!typed) {
    digits.value[i] = ''
    el.value = ''
    return
  }
  // Автозаповнення ОС може вставити кілька цифр в одне поле.
  fill(i, typed)
}

function fill(start: number, text: string) {
  const chars = text.replace(/\D/g, '').slice(0, LENGTH - start)
  chars.split('').forEach((c, k) => (digits.value[start + k] = c))
  nextTick(() => {
    syncDom()
    focusAt(start + chars.length)
    emitIfComplete()
  })
}

function onPaste(e: ClipboardEvent) {
  e.preventDefault()
  const text = e.clipboardData?.getData('text') ?? ''
  if (!/\d/.test(text)) return
  digits.value = Array(LENGTH).fill('')
  fill(0, text)
}

function onKeydown(i: number, e: KeyboardEvent) {
  if (e.key === 'Backspace' && !digits.value[i] && i > 0) {
    e.preventDefault()
    digits.value[i - 1] = ''
    syncDom()
    focusAt(i - 1)
  } else if (e.key === 'ArrowLeft') {
    e.preventDefault()
    focusAt(i - 1)
  } else if (e.key === 'ArrowRight') {
    e.preventDefault()
    focusAt(i + 1)
  }
}

/** Очистити поля й повернути фокус на перше (після помилки коду). */
function reset() {
  digits.value = Array(LENGTH).fill('')
  nextTick(() => {
    syncDom()
    focusAt(0)
  })
}

defineExpose({ reset, focus: () => focusAt(0) })
</script>

<template>
  <div class="code" role="group" aria-label="Код із листа">
    <input
      v-for="(_, i) in LENGTH"
      :key="i"
      :ref="(el) => (fields[i] = el as HTMLInputElement)"
      class="cell"
      :class="{ bad: invalid }"
      type="text"
      inputmode="numeric"
      pattern="[0-9]*"
      maxlength="6"
      :autocomplete="i === 0 ? 'one-time-code' : 'off'"
      :aria-label="`Цифра ${i + 1} з ${LENGTH}`"
      :aria-invalid="invalid || undefined"
      :disabled="disabled"
      @input="onInput(i, $event)"
      @keydown="onKeydown(i, $event)"
      @paste="onPaste"
      @focus="($event.target as HTMLInputElement).select()"
    />
  </div>
</template>

<style scoped>
.code {
  display: flex;
  gap: 10px;
  justify-content: center;
}
.cell {
  width: 48px;
  height: 58px;
  border: 1.5px solid var(--e-line-2);
  border-radius: 12px;
  background: var(--e-card);
  color: var(--e-ink);
  font: 600 24px/1 var(--e-serif);
  text-align: center;
  caret-color: var(--e-acc);
}
.cell:focus {
  outline: none;
  border-color: var(--e-acc);
  box-shadow: 0 0 0 3px var(--e-acc-soft);
}
.cell.bad {
  border-color: var(--e-err);
}
.cell:disabled {
  opacity: 0.6;
}
</style>

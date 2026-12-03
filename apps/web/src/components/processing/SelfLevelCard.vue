<script setup lang="ts">
import type { SelfLevel } from '@/api/types'

/** Самооцінка знайомства з темою книги: задає рівень тем, яких тест рівня не зачепить (ADR-0026). */
defineProps<{ modelValue: SelfLevel | null }>()
const emit = defineEmits<{ 'update:modelValue': [value: SelfLevel | null] }>()

const LEVELS: { value: SelfLevel; label: string; hint: string }[] = [
  { value: 'novice', label: 'Новачок', hint: 'Тема для мене нова' },
  { value: 'some', label: 'Щось знаю', hint: 'Знайомий з основами' },
  { value: 'confident', label: 'Впевнено', hint: 'Хочу освіжити й поглибити' },
]
</script>

<template>
  <fieldset class="sl" data-test="self-level">
    <legend class="sl-vh">Наскільки ви вже знайомі з темою книги?</legend>
    <button
      v-for="l in LEVELS"
      :key="l.value"
      class="sl-opt"
      type="button"
      data-test="self-level-option"
      :aria-pressed="modelValue === l.value"
      @click="emit('update:modelValue', modelValue === l.value ? null : l.value)"
    >
      <span class="sl-label">{{ l.label }}</span>
      <span class="sl-hint">{{ l.hint }}</span>
    </button>
  </fieldset>
</template>

<style>
.sl {
  border: 0;
  margin: 0;
  padding: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.sl-vh {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.sl-opt {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  min-height: 56px;
  padding: 12px 18px;
  border: 0;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  text-align: left;
}
.sl-opt[aria-pressed='true'] {
  box-shadow: 0 0 0 2px var(--e-acc);
  background: var(--e-acc-soft);
}
.sl-opt:focus-visible {
  outline: 2px solid var(--e-acc);
  outline-offset: 2px;
}
.sl-label {
  font-size: 16px;
  font-weight: 600;
}
.sl-hint {
  font-size: 14px;
  color: var(--e-ink-2);
}
</style>

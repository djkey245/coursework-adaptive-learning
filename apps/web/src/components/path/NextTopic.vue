<script setup lang="ts">
import { minutesText } from '@/lib/format'
import { plural } from '@/lib/plural'

defineProps<{
  name: string
  description: string
  stageNumber: number
  stageCount: number
  minutes: number
  ideas: number
}>()
const emit = defineEmits<{ open: []; know: [] }>()
</script>

<template>
  <section class="e-next" aria-label="Наступна тема" data-test="next-topic">
    <div class="k">
      Наступна тема, етап {{ stageNumber }} з {{ stageCount }}, {{ minutesText(minutes) }},
      {{ plural(ideas, 'ідея', 'ідеї', 'ідей') }}
    </div>
    <h1>{{ name }}</h1>
    <p>{{ description }}</p>
    <div class="e-actions">
      <button class="e-btn" type="button" data-test="next-open" @click="emit('open')">
        Переглянути тему
      </button>
      <button class="e-link" type="button" data-test="next-know" @click="emit('know')">
        Я це вже знаю
      </button>
    </div>
  </section>
</template>

<style>
.e-next {
  background: var(--e-card);
  border-radius: 22px;
  padding: 28px 28px 24px;
  box-shadow: var(--e-shadow);
}
.e-next .k {
  color: var(--e-ink-2);
  font-size: 15px;
}
.e-next h1 {
  font: 600 32px/1.15 var(--e-serif);
  letter-spacing: -0.015em;
  margin: 6px 0 10px;
  text-wrap: balance;
}
.e-next p {
  color: var(--e-ink-2);
  margin: 0 0 22px;
  max-width: 56ch;
}
.e-actions {
  display: flex;
  gap: 8px 12px;
  align-items: center;
  flex-wrap: wrap;
}
</style>

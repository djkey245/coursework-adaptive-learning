<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

/**
 * Очікування, поки модель складає питання (≈5–15 с): скелет картки питання з мерехтінням
 * і кроки, що змінюються. Останній крок тримається, доки питання не прийдуть.
 */
const props = defineProps<{ reading?: string }>()

const STEP_MS = 2600
const step = ref(0)
const steps = computed(() => [
  props.reading ? `Читаю ${props.reading}` : 'Читаю сторінки теми',
  'Виділяю головні ідеї',
  'Формулюю питання',
  'Звіряю відповіді з текстом книги',
])
let timer: ReturnType<typeof setInterval> | undefined

onMounted(() => {
  timer = setInterval(() => {
    if (step.value < steps.value.length - 1) step.value++
  }, STEP_MS)
})
onBeforeUnmount(() => clearInterval(timer))
</script>

<template>
  <div class="ql" role="status" aria-live="polite" data-test="check-loading">
    <div class="ql-card" aria-hidden="true">
      <span class="ql-bar w30" />
      <span class="ql-bar w90 tall" />
      <span class="ql-bar w70 tall" />
      <span v-for="i in 4" :key="i" class="ql-opt" />
    </div>
    <ol class="ql-steps">
      <li
        v-for="(s, i) in steps"
        :key="i"
        :class="{ done: i < step, on: i === step }"
        :aria-current="i === step ? 'step' : undefined"
      >
        <i />{{ s }}
      </li>
    </ol>
  </div>
</template>

<style>
.ql {
  display: grid;
  gap: 24px;
}
.ql-card {
  display: grid;
  gap: 10px;
  padding: 20px;
  border-radius: 18px;
  background: var(--e-paper);
  box-shadow: inset 0 0 0 1px var(--e-line);
}
.ql-bar,
.ql-opt {
  display: block;
  border-radius: 8px;
  background: linear-gradient(
      100deg,
      transparent 20%,
      color-mix(in srgb, var(--e-ink) 8%, transparent) 40%,
      transparent 60%
    )
    var(--e-line);
  background-size: 220% 100%;
  animation: ql-shine 1.6s linear infinite;
}
.ql-bar {
  height: 12px;
}
.ql-bar.tall {
  height: 20px;
}
.ql-bar.w30 {
  width: 30%;
  margin-bottom: 6px;
}
.ql-bar.w90 {
  width: 90%;
}
.ql-bar.w70 {
  width: 70%;
  margin-bottom: 8px;
}
.ql-opt {
  height: 52px;
  border-radius: 14px;
}
.ql-opt:nth-of-type(2n) {
  animation-delay: 0.15s;
}
.ql-steps {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  gap: 10px;
}
.ql-steps li {
  display: flex;
  align-items: center;
  gap: 12px;
  color: var(--e-ink-2);
  font-size: 15px;
  opacity: 0.45;
  transition:
    opacity 0.3s var(--e-ease),
    color 0.3s var(--e-ease);
}
.ql-steps li.done {
  opacity: 0.8;
}
.ql-steps li.on {
  opacity: 1;
  color: var(--e-ink);
}
.ql-steps i {
  flex: none;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px var(--e-line-2, var(--e-line));
}
.ql-steps li.done i {
  background: var(--e-acc);
  box-shadow: none;
}
.ql-steps li.on i {
  box-shadow: inset 0 0 0 2px var(--e-acc);
  animation: ql-pulse 1.2s var(--e-ease) infinite;
}
@keyframes ql-shine {
  from {
    background-position: 120% 0;
  }
  to {
    background-position: -100% 0;
  }
}
@keyframes ql-pulse {
  50% {
    box-shadow:
      inset 0 0 0 2px var(--e-acc),
      0 0 0 5px color-mix(in srgb, var(--e-acc) 22%, transparent);
  }
}
@media (prefers-reduced-motion: reduce) {
  .ql-bar,
  .ql-opt,
  .ql-steps li.on i {
    animation: none;
  }
}
</style>

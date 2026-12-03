<script setup lang="ts">
import { computed, ref } from 'vue'
import type { Project, RunProgress } from '@/api/types'
import Icon from '@/components/ui/Icon.vue'
import { countLines } from '@/progress/counts'
import { stageLabel, stepLines } from '@/progress/steps'

/** Компактний прогрес обробки: «етап · час» завжди видно, кроки й лічильники — за «Деталі». */
const props = defineProps<{
  project: Project
  progress: RunProgress | null
  /** Підпис часу (відлік), готовий з `useCountdown`. */
  eta: string
}>()
defineEmits<{ wrongProfile: [] }>()

const PROFILE_NAME = { default: 'загальний', humanities: 'гуманітарний' } as const

const open = ref(false)
const lines = computed(() => (props.progress ? stepLines(props.progress) : []))
const counts = computed(() => countLines(props.progress?.counts))
/** Обробку завершено: замість «обробляється» — підсумок, без підказки й зміни профілю. */
const done = computed(
  () => props.progress?.status === 'done' || props.project.book.status === 'done',
)
// `book.status` може стати `done` раніше за подію прогресу — підпис етапу не відстає.
const stage = computed(() => (done.value ? 'Книгу оброблено' : stageLabel(props.progress)))
const fraction = computed(() => {
  const p = props.progress
  return p?.step_count ? Math.min(1, (p.steps_done ?? 0) / p.step_count) : 0
})
</script>

<template>
  <aside class="pr-side" data-test="processing">
    <div class="pr-row">
      <div class="pr-line">
        <!-- Озвучуємо лише зміну етапу: щосекундний відлік не live, щоб не перебивати тест. -->
        <span class="pr-live" aria-live="polite">
          <Transition name="stage" mode="out-in">
            <span :key="stage" class="pr-stage" data-test="stage">{{ stage }}</span>
          </Transition>
        </span>
        <span v-if="eta" class="pr-eta" data-test="eta">{{ eta }}</span>
      </div>
      <button
        class="e-link pr-toggle"
        type="button"
        :aria-expanded="open"
        data-test="details-toggle"
        @click="open = !open"
      >
        Деталі
      </button>
    </div>

    <div
      class="e-track"
      role="progressbar"
      aria-label="Обробка книги"
      :aria-valuenow="Math.round(fraction * 100)"
      aria-valuemin="0"
      aria-valuemax="100"
    >
      <i :style="{ width: `${Math.round(fraction * 100)}%` }" />
    </div>

    <div v-if="open" class="pr-details" data-test="details">
      <ol v-if="lines.length" class="pr-steps" data-test="steps">
        <li v-for="line in lines" :key="line.label" :class="line.state">
          <span class="ic"><Icon v-if="line.state === 'done'" name="check" /></span>
          <span>{{ line.label }}</span>
        </li>
      </ol>

      <ul v-if="counts.length" class="pr-counts" data-test="counts">
        <li v-for="c in counts" :key="c">{{ c }}</li>
      </ul>

      <p class="pr-profile" data-test="profile">
        Профіль книги: <b>{{ PROFILE_NAME[project.book.profile] }}</b>
        <button
          v-if="!done"
          class="e-link"
          type="button"
          data-test="wrong-profile"
          @click="$emit('wrongProfile')"
        >
          Це не так
        </button>
      </p>
      <p v-if="!done" class="pr-hint">
        Сторінку можна закрити: обробка триває, книга з’явиться в бібліотеці.
      </p>
    </div>
  </aside>
</template>

<style>
.pr-side {
  padding: 20px 24px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  min-width: 0;
}
.pr-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
}
.pr-line {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 2px 10px;
  min-width: 0;
}
.pr-stage {
  display: inline-block;
  font-weight: 500;
  font-size: 15px;
}
.pr-eta {
  font-size: 14px;
  color: var(--e-ink-2);
  font-variant-numeric: tabular-nums;
}
.pr-eta::before {
  content: '·';
  margin-right: 10px;
}
.pr-toggle {
  min-height: 44px;
  min-width: 64px;
  flex: none;
}
.pr-details {
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.stage-enter-active,
.stage-leave-active {
  transition:
    opacity 250ms var(--e-ease),
    transform 250ms var(--e-ease);
}
.stage-enter-from {
  opacity: 0;
  transform: translateY(6px);
}
.stage-leave-to {
  opacity: 0;
  transform: translateY(-6px);
}
@media (prefers-reduced-motion: reduce) {
  .stage-enter-active,
  .stage-leave-active {
    transition: none;
  }
  .stage-enter-from,
  .stage-leave-to {
    transform: none;
  }
}
.pr-steps {
  list-style: none;
  margin: 0;
  padding: 0;
}
.pr-steps li {
  display: grid;
  grid-template-columns: 24px 1fr;
  gap: 12px;
  align-items: start;
  padding: 8px 0;
  color: var(--e-ink-2);
  font-size: 15px;
}
.pr-steps .ic {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px var(--e-line-2);
  display: grid;
  place-items: center;
  margin-top: 1px;
}
.pr-steps .done {
  color: var(--e-ink);
}
.pr-steps .done .ic {
  background: var(--e-acc);
  box-shadow: none;
  color: #fff;
}
.pr-steps .done .e-svg {
  width: 14px;
  height: 14px;
  stroke-width: 2.5;
}
.pr-steps .active {
  color: var(--e-ink);
  font-weight: 500;
}
.pr-steps .active .ic {
  box-shadow: inset 0 0 0 2.5px var(--e-acc);
}
.pr-counts {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.pr-counts li {
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.pr-profile {
  margin: 0;
  font-size: 14px;
  color: var(--e-ink-2);
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 2px 6px;
}
.pr-profile b {
  color: var(--e-ink);
  font-weight: 600;
}
.pr-hint {
  margin: 0;
  font-size: 13px;
  color: var(--e-ink-2);
}
</style>

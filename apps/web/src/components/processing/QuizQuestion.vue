<script setup lang="ts">
import { ref } from 'vue'
import { ApiError } from '@/api/client'
import type { QuizQuestion } from '@/api/types'
import Icon from '@/components/ui/Icon.vue'

const props = defineProps<{
  question: QuizQuestion
  /** Відправляє вибір; повертає правильність і цитату (правильного варіанта браузер не знає). */
  answer: (index: number) => Promise<{ correct: boolean; quote: string } | null>
  /** Підпис кнопки після вердикту: «Далі» або «До шляху», коли книгу вже оброблено. */
  nextLabel?: string
  nextBusy?: boolean
}>()
const emit = defineEmits<{ next: [] }>()

const chosen = ref<number | null>(null)
const result = ref<{ correct: boolean; quote: string } | null>(null)
const busy = ref(false)
const error = ref('')

async function pick(i: number) {
  if (busy.value || result.value) return
  busy.value = true
  error.value = ''
  chosen.value = i
  try {
    result.value = await props.answer(i)
    if (!result.value) chosen.value = null
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    chosen.value = null
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <section class="qq" data-test="quiz-question" aria-labelledby="qq-stem">
    <p class="qq-lead">Кілька питань про зміст, щоб скоротити ваш шлях</p>
    <h2 id="qq-stem">{{ question.stem }}</h2>

    <div class="qq-opts" role="group" aria-labelledby="qq-stem">
      <button
        v-for="(opt, i) in question.options"
        :key="i"
        class="qq-opt"
        type="button"
        data-test="option"
        :aria-pressed="chosen === i"
        :disabled="busy || result !== null"
        @click="pick(i)"
      >
        <span class="m"><Icon name="check" /></span>
        <span>{{ opt }}</span>
      </button>
    </div>

    <p v-if="error" class="qq-err" role="alert">{{ error }}</p>

    <div v-if="result" class="qq-result" role="status" data-test="result">
      <b :class="result.correct ? 'ok' : 'no'" data-test="verdict">{{
        result.correct ? 'Правильно' : 'Не зовсім'
      }}</b>
      <blockquote v-if="result.quote" data-test="quote">{{ result.quote }}</blockquote>
    </div>

    <div v-if="result" class="qq-nav">
      <span class="sp" />
      <button
        class="e-btn"
        type="button"
        data-test="next"
        :disabled="nextBusy"
        @click="emit('next')"
      >
        {{ nextLabel ?? 'Далі' }}
      </button>
    </div>
  </section>
</template>

<style>
.qq {
  max-width: 640px;
  width: 100%;
  margin: 0 auto;
  padding: 40px 32px 48px;
  display: flex;
  flex-direction: column;
}
.qq-lead {
  color: var(--e-ink-2);
  font-size: 15px;
  margin: 0 0 12px;
}
.qq h2 {
  font: 600 26px/1.25 var(--e-serif);
  letter-spacing: -0.01em;
  margin: 0 0 32px;
  text-wrap: balance;
}
.qq-opts {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.qq-opt {
  display: grid;
  grid-template-columns: 24px 1fr;
  gap: 14px;
  align-items: center;
  width: 100%;
  min-height: 60px;
  padding: 12px 18px;
  border: 0;
  border-radius: 16px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  text-align: left;
  font-size: 16px;
}
.qq-opt:focus-visible {
  outline: 2px solid var(--e-acc);
  outline-offset: 2px;
}
.qq-opt .m {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  box-shadow: inset 0 0 0 2px var(--e-line-2);
  display: grid;
  place-items: center;
  color: #fff;
}
.qq-opt .m .e-svg {
  width: 14px;
  height: 14px;
  stroke-width: 2.5;
  opacity: 0;
}
.qq-opt[aria-pressed='true'] {
  box-shadow: 0 0 0 2px var(--e-acc);
  background: var(--e-acc-soft);
}
.qq-opt[aria-pressed='true'] .m {
  background: var(--e-acc);
  box-shadow: none;
}
.qq-opt[aria-pressed='true'] .m .e-svg {
  opacity: 1;
}
.qq-opt:disabled {
  color: var(--e-ink);
}
.qq-err {
  margin: 14px 0 0;
  color: var(--e-err);
}
.qq-result {
  margin-top: 28px;
  padding: 16px 18px;
  border-radius: 16px;
  background: var(--e-acc-soft);
}
.qq-result b {
  display: block;
  margin-bottom: 6px;
  color: var(--e-acc-ink);
}
.qq-result blockquote {
  margin: 0;
  font: 400 16px/1.55 var(--e-serif);
}
.qq-nav {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 40px;
}
.qq-nav .sp {
  flex: 1;
}
</style>

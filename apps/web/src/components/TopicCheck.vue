<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type { TopicCheck, TopicCheckAnswer, TopicVerdict } from '@/api/types'
import Modal from '@/components/Modal.vue'
import QuizLoader from '@/components/QuizLoader.vue'
import Icon from '@/components/ui/Icon.vue'
import { useKnown } from '@/stores/known'
import { useProject } from '@/stores/project'

/**
 * «Перевірити себе» за темою: у шторці — кнопка, сам квіз — у модальному вікні. 5 питань по
 * одному, після кожного — вердикт, цитата й сторінка (відкриває читалку). Наприкінці — висновок;
 * шлях не змінюється, лише пропонується «Я це вже знаю».
 */
const props = defineProps<{ sphereId: string; topic: string; reading: string }>()
const emit = defineEmits<{ read: [page: number | null] }>()

const SIZE = 5

const project = useProject()
const known = useKnown()

const check = ref<TopicCheck | null>(null)
const index = ref(0)
const last = ref<(TopicCheckAnswer & { choice: number }) | null>(null)
const busy = ref(false)
const error = ref('')
const open = ref(false)

const VERDICT: Record<TopicVerdict, { title: string; text: string }> = {
  known: {
    title: 'Схоже, ви знаєте цю тему',
    text: 'Можна позначити її знайомою — у шляху вона лишиться з позначкою й не рахуватиметься в часі.',
  },
  review: {
    title: 'Варто повторити',
    text: 'Основу ви знаєте, але є прогалини. Перечитайте сторінки теми.',
  },
  focus: {
    title: 'Тут слабке місце',
    text: 'Почніть зі сторінок теми, а потім перевірте себе ще раз.',
  },
}

const question = computed(() => check.value?.questions[index.value] ?? null)
const total = computed(() => check.value?.questions.length ?? 0)
const result = computed(() => (last.value ? null : check.value?.result) ?? null)
const isKnown = computed(() => known.set.has(props.sphereId))
/** Відповіді по питаннях для смужки прогресу: true/false — відповіли, null — ще ні. */
const marks = computed(() => check.value?.questions.map((q) => q.correct) ?? [])

watch(
  () => props.sphereId,
  () => reset(),
)

function reset() {
  attempt++
  check.value = null
  index.value = 0
  last.value = null
  error.value = ''
  open.value = false
}

async function run<T>(fn: () => Promise<T>): Promise<T | undefined> {
  busy.value = true
  error.value = ''
  try {
    return await fn()
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    error.value = e.message
  } finally {
    busy.value = false
  }
}

// Номер запуску: відповідь попереднього (вікно закрили й відкрили знову) не потрапляє в нове.
let attempt = 0

async function start() {
  const projectId = project.projectId
  const sphere = props.sphereId
  if (!projectId) return
  const token = ++attempt
  open.value = true
  check.value = null
  index.value = 0
  last.value = null
  busy.value = true
  error.value = ''
  try {
    const fresh = await api.check.start(projectId, sphere)
    if (token === attempt && props.sphereId === sphere && open.value) check.value = fresh
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    if (token === attempt) error.value = e.message
  } finally {
    // Стан очікування належить лише останньому запуску.
    if (token === attempt) busy.value = false
  }
}

async function pick(choice: number) {
  const projectId = project.projectId
  const c = check.value
  const q = question.value
  if (!projectId || !c || !q || busy.value || last.value) return
  const out = await run(() => api.check.answer(projectId, c.id, q.id, choice))
  if (!out || check.value?.id !== c.id) return
  last.value = { ...out, choice }
  check.value = out.check
}

function next() {
  last.value = null
  if (index.value < total.value - 1) index.value++
}

function pages(a: number, b: number): string {
  return a === b ? `с. ${a}` : `с. ${a}–${b}`
}
</script>

<template>
  <section class="tc" data-test="topic-check">
    <button class="e-btn wide ghost" type="button" data-test="check-start" @click="start">
      Перевірити себе · {{ SIZE }} питань
    </button>

    <Modal v-if="open" :label="`Перевірка: ${topic}`" @close="reset">
      <template #title>
        <div class="tc-head">
          <small>Перевірка теми</small>
          <b>{{ topic }}</b>
        </div>
      </template>

      <div v-if="marks.length" class="tc-track" aria-hidden="true">
        <i
          v-for="(m, i) in marks"
          :key="i"
          :class="{ ok: m === true, no: m === false, cur: !result && i === index }"
        />
      </div>

      <QuizLoader v-if="busy && !check" :reading="reading" />

      <div v-else-if="result" class="tc-result" :class="result.verdict" data-test="check-result">
        <b class="tc-score">{{ result.correct }} з {{ result.total }}</b>
        <h3>{{ VERDICT[result.verdict].title }}</h3>
        <p>{{ VERDICT[result.verdict].text }}</p>
        <div class="tc-nav">
          <button
            v-if="result.verdict === 'known' && !isKnown"
            class="e-btn"
            type="button"
            data-test="check-known"
            @click="known.markWithUndo([sphereId], true)"
          >
            Я це вже знаю
          </button>
          <button
            v-if="result.verdict !== 'known' && reading"
            class="e-btn"
            type="button"
            data-test="check-read"
            @click="emit('read', null)"
          >
            <Icon name="book" />Читати {{ reading }}
          </button>
          <button class="e-link" type="button" data-test="check-again" @click="start">
            Пройти ще раз
          </button>
          <button class="e-link" type="button" data-test="check-close" @click="reset">
            Закрити
          </button>
        </div>
      </div>

      <div v-else-if="question" class="tc-q" data-test="check-question">
        <small>Питання {{ index + 1 }} з {{ total }}</small>
        <h3>{{ question.stem }}</h3>
        <div class="tc-opts" role="group">
          <button
            v-for="(opt, i) in question.options"
            :key="i"
            class="tc-opt"
            :class="{
              ok: last?.choice === i && last.correct,
              no: last?.choice === i && !last.correct,
            }"
            type="button"
            data-test="check-option"
            :disabled="busy || !!last"
            @click="pick(i)"
          >
            <span class="tc-key">{{ 'АБВГ'[i] }}</span>{{ opt }}
          </button>
        </div>
        <div v-if="last" class="tc-verdict" role="status" data-test="check-verdict">
          <b :class="last.correct ? 'ok' : 'no'">{{ last.correct ? 'Правильно' : 'Не зовсім' }}</b>
          <blockquote>{{ last.quote }}</blockquote>
          <button
            class="e-link tc-page"
            type="button"
            data-test="check-page"
            @click="emit('read', last.page_start)"
          >
            <Icon name="book" />{{ pages(last.page_start, last.page_end) }}
          </button>
        </div>
      </div>

      <div v-if="error" class="tc-err" role="alert">
        <p>{{ error }}</p>
        <button v-if="!check" class="e-btn sm" type="button" @click="start">Повторити</button>
      </div>

      <template v-if="last && !result" #foot>
        <div class="tc-nav end">
          <button class="e-btn" type="button" data-test="check-next" @click="next">
            {{ index < total - 1 ? 'Далі' : 'Підсумок' }}
          </button>
        </div>
      </template>
    </Modal>
  </section>
</template>

<style>
.tc {
  margin: 10px 0 0;
}
.tc-head {
  display: grid;
}
.tc-head small {
  color: var(--e-ink-2);
  font-size: 13px;
}
.tc-head b {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.tc-track {
  display: flex;
  gap: 6px;
  margin: -4px 0 20px;
}
.tc-track i {
  flex: 1;
  height: 4px;
  border-radius: 2px;
  background: var(--e-line);
  transition: background 0.25s var(--e-ease);
}
.tc-track i.cur {
  background: var(--e-ink-2);
}
.tc-track i.ok {
  background: var(--e-acc);
}
.tc-track i.no {
  background: var(--e-hl-bar);
}
.tc-q small {
  color: var(--e-ink-2);
  font-size: 14px;
}
.tc-q h3,
.tc-result h3 {
  font: 600 22px/1.3 var(--e-serif);
  margin: 6px 0 18px;
}
.tc-opts {
  display: grid;
  gap: 10px;
}
.tc-opt {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  min-height: 56px;
  padding: 14px 16px;
  border: 0;
  border-radius: 14px;
  background: var(--e-paper);
  box-shadow: inset 0 0 0 1px var(--e-line);
  color: inherit;
  text-align: left;
  font-size: 16px;
  line-height: 1.45;
  transition: box-shadow 0.15s var(--e-ease);
}
.tc-opt:not(:disabled):hover {
  box-shadow: inset 0 0 0 1.5px var(--e-ink-2);
}
.tc-key {
  flex: none;
  display: grid;
  place-items: center;
  width: 26px;
  height: 26px;
  border-radius: 8px;
  background: var(--e-line);
  font-size: 13px;
  font-weight: 600;
  color: var(--e-ink-2);
}
.tc-opt.ok {
  box-shadow: inset 0 0 0 2px var(--e-acc);
}
.tc-opt.ok .tc-key {
  background: var(--e-acc);
  color: var(--e-card);
}
.tc-opt.no {
  box-shadow: inset 0 0 0 2px var(--e-hl-bar);
}
.tc-opt.no .tc-key {
  background: var(--e-hl-bar);
  color: var(--e-card);
}
.tc-verdict {
  margin-top: 18px;
  padding: 14px 16px;
  border-radius: 14px;
  background: var(--e-paper);
}
.tc-verdict b.ok {
  color: var(--e-acc);
}
.tc-verdict b.no {
  color: var(--e-hl-bar);
}
.tc-verdict blockquote {
  margin: 8px 0;
  font: italic 15px/1.55 var(--e-serif);
  color: var(--e-ink-2);
}
.tc-page {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 14px;
}
.tc-nav {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 18px;
  margin-top: 18px;
}
.tc-nav.end {
  justify-content: flex-end;
  margin: 0;
}
.tc-nav .e-btn {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}
.tc-result {
  text-align: left;
}
.tc-score {
  display: inline-block;
  padding: 6px 12px;
  border-radius: 999px;
  background: var(--e-line);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.tc-result.known .tc-score {
  background: var(--e-acc-soft);
  color: var(--e-acc-ink);
}
.tc-result.focus .tc-score {
  background: var(--e-hl);
  color: light-dark(#7a5a0c, var(--e-hl-bar));
}
.tc-result p {
  margin: 0;
  color: var(--e-ink-2);
}
.tc-err {
  color: var(--e-err);
  margin-top: 12px;
}
.tc-err p {
  margin: 0 0 8px;
}
</style>

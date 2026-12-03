<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { ApiError } from '@/api/client'
import type { QuizQuestion, SelfLevel } from '@/api/types'
import GoalForm from '@/components/GoalForm.vue'
import { getGoalDraft, setGoalDraft } from '@/lib/drafts'
import { useProject, type OnboardingStep } from '@/stores/project'
import BaseQuestions from './BaseQuestions.vue'
import KnownChapters from './KnownChapters.vue'
import QuizQuestionCard from './QuizQuestion.vue'
import SelfLevelCard from './SelfLevelCard.vue'

/**
 * Потік карток після завантаження: ціль із метою → темп і термін → самооцінка → відомі розділи →
 * тест рівня → очікування. Тест: 5 обов'язкових питань, додаткові — поки книга обробляється.
 */
const store = useProject()

const ORDER: OnboardingStep[] = ['goal', 'pace', 'level', 'chapters', 'quiz']
const projectId = computed(() => store.projectId ?? '')

const goal = ref(getGoalDraft(projectId.value) ?? store.plan?.goal ?? '')
const busy = ref(false)
const error = ref('')
const prefsSaving = ref(false)
const prefsError = ref('')
/** Питання, на яке щойно відповіли: лишається на екрані з вердиктом до «Далі». */
const pinned = ref<QuizQuestion | null>(null)

const step = computed(() => store.onboardingStep)
/** Книгу ще обробляють: від цього залежать підказки про очікування. */
const processing = computed(() => store.status !== 'done')
const quiz = computed(() => store.quiz)
/** Книгу оброблено: нових питань більше не добираємо, закінчуємо тими, що вже є. */
const canLeave = computed(() => store.status === 'done')
/**
 * Книгу оброблено на очах учня: після обов'язкових питань нових не даємо. Питання, що було на
 * екрані в цю мить, можна доповісти, а далі одразу шлях — без проміжного «Книга готова».
 */
const wrapUp = computed(() => canLeave.value && store.watched)
/** Питання, яке було на екрані, коли обробка закінчилась. */
const lastId = ref<string | null>(null)
const displayed = computed(() => {
  if (pinned.value) return pinned.value
  const current = store.quizActive ? quiz.value?.current : null
  if (!current) return null
  return !wrapUp.value || current.id === lastId.value ? current : null
})
const leaving = ref(false)

const goalError = computed(
  () =>
    store.goalError ||
    (store.plan?.needs_clarification
      ? 'Жодна тема книги не підходить під цю ціль. Опишіть, що саме хочете вивчити.'
      : ''),
)

/** Що показати на кроці тесту, коли поточного питання немає. */
const gap = computed<'wait' | 'run-failed' | 'failed' | 'stub'>(() => {
  const q = quiz.value
  if (!store.quizActive || !q) return 'wait'
  // Обробка книги впала: нових питань не буде, лишається завершити тест.
  if (store.status === 'failed') return 'run-failed'
  if (q.status === 'failed') return 'failed'
  const pending = q.status === 'generating' || q.status === 'not_ready'
  // Усі 12 питань пройдено, а книга ще обробляється: чекаємо на шлях.
  if (q.budget !== null && q.remaining_in_budget === 0 && !pending) return 'wait'
  return 'stub'
})

// Резервне опитування, поки учень чекає на «Добираю питання…» (якщо WebSocket-подія загубилася).
let stubTimer: ReturnType<typeof setInterval> | null = null
function stopStubPoll() {
  if (stubTimer !== null) {
    clearInterval(stubTimer)
    stubTimer = null
  }
}
watch(
  () => step.value === 'quiz' && !displayed.value && gap.value === 'stub',
  (waiting) => {
    stopStubPoll()
    if (waiting) {
      stubTimer = setInterval(() => {
        void store.refreshQuiz().catch(() => {})
      }, 4000)
    }
  },
  { immediate: true },
)
onBeforeUnmount(stopStubPoll)

watch(
  wrapUp,
  (on, was) => {
    // `was === undefined` — перший запуск: книга вже була готова, коли потік змонтувався.
    if (on && !was && step.value === 'quiz')
      lastId.value = pinned.value?.id ?? quiz.value?.current?.id ?? null
  },
  { immediate: true },
)

/** Завершує тест і відкриває шлях (вкладки), минаючи «Книга готова». */
async function toPath() {
  if (leaving.value) return
  leaving.value = true
  error.value = ''
  try {
    store.dismissReady()
    if (store.quizActive) await store.quizFinish()
    pinned.value = null
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    error.value = e.message
  } finally {
    leaving.value = false
  }
}

// Книга готова, обов'язкові пройдено, а на екрані питання немає — одразу на шлях.
watch(
  () => canLeave.value && step.value === 'quiz' && store.quizActive && !displayed.value,
  (go) => {
    if (go && !error.value) void toPath()
  },
  { immediate: true },
)

function onNext() {
  if (wrapUp.value) void toPath()
  else pinned.value = null
}

function go(delta: number) {
  const next = ORDER[ORDER.indexOf(step.value) + delta]
  if (next) store.onboardingStep = next
}

function onGoal(value: string) {
  goal.value = value
  setGoalDraft(projectId.value, value)
}

async function submitGoal() {
  if (busy.value || !goal.value.trim()) return
  busy.value = true
  try {
    if (await store.submitGoal(goal.value.trim())) go(1)
  } finally {
    busy.value = false
  }
}

const selfLevel = ref<SelfLevel | null>(store.plan?.self_level ?? null)
const knownSections = ref<string[]>(store.plan?.known_sections ?? [])
watch(
  () => store.plan,
  (plan) => {
    // План приходить із запізненням: підставляємо збережене, поки учень нічого не вибрав.
    if (!plan) return
    if (selfLevel.value === null) selfLevel.value = plan.self_level
    if (knownSections.value.length === 0) knownSections.value = plan.known_sections ?? []
  },
)

function pickLevel(value: SelfLevel | null) {
  selfLevel.value = value
  void savePrefs({ self_level: value })
}

/** Відомі розділи зберігаються одним запитом на «Далі»: кожен клік не перебудовує шлях. */
async function saveChapters() {
  const saved = store.plan?.known_sections ?? []
  const same =
    saved.length === knownSections.value.length &&
    saved.every((a) => knownSections.value.includes(a))
  if (!same) await savePrefs({ known_sections: knownSections.value })
  if (!prefsError.value) go(1)
}

async function savePrefs(patch: Parameters<typeof store.savePrefs>[0]) {
  prefsSaving.value = true
  prefsError.value = ''
  try {
    await store.savePrefs(patch)
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    prefsError.value = e.message
  } finally {
    prefsSaving.value = false
  }
}

async function answer(choice: number) {
  // Фіксуємо питання до відповіді: стор одразу отримує наступне, а вердикт має лишитись на цьому.
  pinned.value = displayed.value
  try {
    const out = await store.quizAnswer(choice)
    if (!out) pinned.value = null
    return out
  } catch (e) {
    pinned.value = null
    throw e
  }
}

async function act(fn: () => Promise<void>) {
  busy.value = true
  error.value = ''
  try {
    await fn()
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    error.value = e.message
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <div class="ob" data-test="onboarding">
    <section v-if="step === 'goal'" class="ob-card" data-test="card-goal">
      <h2>Чого ви хочете навчитись?</h2>
      <p class="ob-sub">Ціль визначає, які теми потрапляють у ваш шлях.</p>
      <GoalForm
        :model-value="goal"
        bare
        :error="goalError"
        @update:model-value="onGoal"
        @submit="submitGoal"
      />
      <div class="ob-nav">
        <span class="sp" />
        <button
          class="e-btn"
          type="button"
          data-test="next"
          :disabled="busy || !goal.trim()"
          @click="submitGoal"
        >
          {{ busy ? 'Зберігаю…' : 'Далі' }}
        </button>
      </div>
    </section>

    <section v-else-if="step === 'pace'" class="ob-card" data-test="card-pace">
      <h2>Темп і термін</h2>
      <p class="ob-sub">За ними шлях розкладається по тижнях.</p>
      <div class="ob-part">
        <BaseQuestions
          :project-id="projectId"
          :plan="store.plan"
          step="pace"
          :saving="prefsSaving"
          :error="prefsError"
          @save="savePrefs"
        />
      </div>
      <div class="ob-nav">
        <button class="e-link" type="button" data-test="back" @click="go(-1)">Назад</button>
        <span class="sp" />
        <button class="e-link" type="button" data-test="skip" @click="go(1)">Пропустити</button>
        <button class="e-btn" type="button" data-test="next" @click="go(1)">Далі</button>
      </div>
    </section>

    <section v-else-if="step === 'level'" class="ob-card" data-test="card-level">
      <h2>Наскільки ви знайомі з темою?</h2>
      <p class="ob-sub">
        Від цього залежить, скільки часу шлях відведе на теми, яких не торкнеться тест.
      </p>
      <SelfLevelCard :model-value="selfLevel" @update:model-value="pickLevel" />
      <p v-if="prefsError" class="ob-err-inline" role="alert">{{ prefsError }}</p>
      <div class="ob-nav">
        <button class="e-link" type="button" data-test="back" @click="go(-1)">Назад</button>
        <span class="sp" />
        <button class="e-link" type="button" data-test="skip" @click="go(1)">Пропустити</button>
        <button class="e-btn" type="button" data-test="next" @click="go(1)">Далі</button>
      </div>
    </section>

    <section v-else-if="step === 'chapters'" class="ob-card" data-test="card-chapters">
      <h2>Які розділи ви вже знаєте?</h2>
      <p class="ob-sub">Позначені розділи не потраплять у шлях, якщо тест не покаже прогалин.</p>
      <KnownChapters v-model="knownSections" :project-id="projectId" />
      <p v-if="prefsError" class="ob-err-inline" role="alert">{{ prefsError }}</p>
      <div class="ob-nav">
        <button class="e-link" type="button" data-test="back" @click="go(-1)">Назад</button>
        <span class="sp" />
        <button class="e-link" type="button" data-test="skip" @click="go(1)">Пропустити</button>
        <button
          class="e-btn"
          type="button"
          data-test="next"
          :disabled="prefsSaving"
          @click="saveChapters"
        >
          Далі
        </button>
      </div>
    </section>

    <template v-else>
      <QuizQuestionCard
        v-if="displayed"
        :key="displayed.id"
        :question="displayed"
        :answer="answer"
        :next-label="wrapUp ? 'До шляху' : 'Далі'"
        :next-busy="leaving"
        @next="onNext"
      />

      <section
        v-else-if="wrapUp && store.quizActive"
        class="ob-card"
        role="status"
        data-test="card-to-path"
      >
        <h2>Книгу оброблено</h2>
        <p class="ob-sub">Складаю ваш шлях з урахуванням відповідей…</p>
      </section>

      <section v-else-if="gap === 'wait'" class="ob-card" role="status" data-test="card-wait">
        <h2>Готуємо ваш шлях</h2>
        <p v-if="processing" class="ob-sub">
          Книга ще обробляється. Щойно вона буде готова, шлях з’явиться тут.
        </p>
        <p v-else class="ob-sub">Книгу оброблено, складаю шлях — він з’явиться за мить.</p>
      </section>

      <section v-else-if="gap === 'run-failed'" class="ob-card" data-test="quiz-run-failed">
        <h2>Нових питань не буде</h2>
        <p class="ob-sub">Обробку книги перервано, але ваші відповіді збережено.</p>
        <div class="ob-nav">
          <button
            class="e-btn"
            type="button"
            data-test="enough"
            :disabled="busy"
            @click="act(store.quizFinish)"
          >
            Досить
          </button>
        </div>
      </section>

      <section v-else-if="gap === 'failed'" class="ob-card" data-test="quiz-failed">
        <h2>Не вдалося підготувати питання</h2>
        <div class="ob-nav">
          <button
            class="e-btn"
            type="button"
            data-test="retry"
            :disabled="busy"
            @click="act(store.quizMore)"
          >
            Повторити
          </button>
          <button
            class="e-link"
            type="button"
            data-test="enough"
            :disabled="busy"
            @click="act(store.quizFinish)"
          >
            Досить
          </button>
        </div>
      </section>

      <section v-else class="ob-card" role="status" data-test="quiz-stub">
        <h2>Добираю питання…</h2>
        <p class="ob-sub">
          {{
            quiz?.answered.length
              ? 'Добираю наступне питання за вашими відповідями.'
              : 'Читаю розділи книги, перше питання з’явиться за мить.'
          }}
        </p>
      </section>

      <p v-if="error" class="ob-err" role="alert">{{ error }}</p>
    </template>
  </div>
</template>

<style>
.ob {
  width: 100%;
}
.ob-card {
  max-width: 640px;
  width: 100%;
  margin: 0 auto;
  padding: 40px 32px 48px;
}
.ob-card h2 {
  font: 600 28px/1.2 var(--e-serif);
  letter-spacing: -0.01em;
  margin: 0 0 14px;
}
.ob-sub {
  color: var(--e-ink-2);
  margin: 0 0 32px;
}
.ob-nav {
  display: flex;
  align-items: center;
  gap: 12px;
  margin-top: 48px;
}
.ob-nav .sp {
  flex: 1;
}
.ob-nav .e-link {
  min-height: 44px;
}
.ob-err {
  max-width: 640px;
  margin: 0 auto;
  padding: 0 32px;
  color: var(--e-err);
}
.ob-part {
  margin-top: 32px;
}
.ob-part .bq {
  padding: 0;
}
.ob-err-inline {
  margin: 16px 0 0;
  color: var(--e-err);
}
</style>

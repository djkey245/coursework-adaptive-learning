/** Стор відкритого проєкту: стан книги, план, тест рівня, роадмап, граф, навички, звіт. */
import { defineStore } from 'pinia'
import { computed, effectScope, ref, shallowRef, watch, type EffectScope, type Ref } from 'vue'
import { ApiError } from '@/api/client'
import { api } from '@/api/endpoints'
import type {
  Graph,
  Plan,
  PlanPatch,
  Project,
  QuizView,
  Report,
  Roadmap,
  RunProgress,
  SkillInfo,
} from '@/api/types'
import { clearGoalDraft } from '@/lib/drafts'
import { useProgress } from '@/progress/useProgress'
import { useQuizLive } from '@/progress/useQuizLive'
import { rememberLastProject } from './library'
import { useToast } from './toast'

export type Screen = 'processing' | 'failed' | 'goal' | 'quiz' | 'ready' | 'tabs'
/** Картки онбордингу: ціль із метою → темп і термін → самооцінка → відомі розділи → тест рівня. */
export type OnboardingStep = 'goal' | 'pace' | 'level' | 'chapters' | 'quiz'

export interface ScreenState {
  /** `book.status` проєкту; `null` — ще невідомий. */
  status: string | null
  /** Ціль задано, уточнена й роадмап її приймає. */
  hasGoal: boolean
  /** Тест рівня є і не завершений (не `finished` і не `unavailable`). */
  quizActive: boolean
  /** «Книга готова» ще не показано, а учень бачив обробку в цій сесії. */
  readyPending: boolean
}

/** Який екран показувати за станом проєкту (чиста функція, без побічних ефектів). */
export function projectScreen(s: ScreenState): Screen {
  // Обробка впала, але учень ще дограє завантажені питання → лишаємось у потоці карток.
  if (s.status === 'failed' && !s.quizActive) return 'failed'
  if (s.status !== 'done') return 'processing'
  if (!s.hasGoal) return 'goal'
  if (s.quizActive) return 'quiz'
  return s.readyPending ? 'ready' : 'tabs'
}

const ACTIVE = ['pending', 'running', 'waiting']
/** Як у RoadmapController: тест не завершено й не `unavailable` → шлях ще не будується (`idle` теж). */
function isQuizActive(q: QuizView | null): boolean {
  return !!q && !q.finished && q.status !== 'unavailable'
}

const GOAL_CODES = ['plan_required', 'goal_unclear']

function progressOf(p: Project): RunProgress | null {
  return Object.keys(p.book.progress).length ? (p.book.progress as RunProgress) : null
}

interface Session {
  scope: EffectScope
  progress: Ref<RunProgress | null>
  etaText: Ref<string>
}

export const useProject = defineStore('project', () => {
  const toast = useToast()
  const projectId = ref<string | null>(null)
  const project = ref<Project | null>(null)
  const plan = ref<Plan | null>(null)
  const roadmap = ref<Roadmap | null>(null)
  const graph = ref<Graph | null>(null)
  const skills = ref<SkillInfo[] | null>(null)
  const report = ref<Report | null>(null)
  const quiz = ref<QuizView | null>(null)
  const onboardingStep = ref<OnboardingStep>('goal')
  /** Роадмап відповів `plan_required`/`goal_unclear`: потрібна (нова) ціль. */
  const goalRequired = ref(false)
  const goalError = ref('')
  /** Учень бачив обробку цієї книги в цій сесії → після тесту покажемо «Книга готова». */
  const watched = ref(false)
  const readyDismissed = ref(false)
  /** Збій довантаження плану після `done`: екран не зависає, а пропонує повтор. */
  const settleError = ref('')
  const initialProgress = ref<RunProgress | null>(null)
  const session = shallowRef<Session | null>(null)
  /** Початковий крок карток визначено за першим планом проєкту. */
  let stepInit = false
  let settling: { id: string; promise: Promise<void> } | null = null

  const progress = computed(() => session.value?.progress.value ?? null)
  const etaText = computed(() => session.value?.etaText.value ?? '')

  /** Термінальний статус події випереджає `book.status`, який оновиться повторним GET. */
  const status = computed<string | null>(() => {
    const live = progress.value?.status
    if (live === 'done' || live === 'failed') return live
    return project.value?.book.status ?? null
  })
  const loaded = computed(() => !!project.value && (status.value !== 'done' || !!plan.value))
  const hasGoal = computed(
    () => !!plan.value?.goal && !plan.value.needs_clarification && !goalRequired.value,
  )
  const quizActive = computed(() => isQuizActive(quiz.value))
  const screen = computed(() =>
    projectScreen({
      status: status.value,
      hasGoal: hasGoal.value,
      quizActive: quizActive.value,
      readyPending: watched.value && !readyDismissed.value,
    }),
  )

  function startSession() {
    const scope = effectScope(true)
    const live = scope.run(() =>
      useProgress(
        projectId,
        initialProgress,
        refreshProject,
        computed(() => project.value?.created_at ?? null),
      ),
    )!
    scope.run(() => useQuizLive(projectId, acceptQuiz, refreshQuiz))
    session.value = { scope, progress: live.progress, etaText: live.countdown.text }
  }

  function stopSession() {
    session.value?.scope.stop()
    session.value = null
  }

  function reset(id: string | null) {
    stopSession()
    // Тост (і його «Скасувати») належить попередньому проєкту.
    toast.hide()
    projectId.value = id
    project.value = null
    plan.value = null
    roadmap.value = null
    graph.value = null
    skills.value = null
    report.value = null
    quiz.value = null
    onboardingStep.value = 'goal'
    goalRequired.value = false
    goalError.value = ''
    watched.value = false
    readyDismissed.value = false
    settleError.value = ''
    initialProgress.value = null
    stepInit = false
    settling = null
    if (id) startSession()
  }

  /** Повторний GET проєкту; повертає прогрес для `useProgress` (наздоганяння). */
  async function refreshProject(): Promise<RunProgress | null> {
    const id = projectId.value
    if (!id) return null
    const fresh = await api.projects.get(id)
    if (projectId.value !== id) return null
    project.value = fresh
    const live = progressOf(fresh)
    initialProgress.value = live
    return live
  }

  watch(
    status,
    (s) => {
      if (s && ACTIVE.includes(s)) watched.value = true
      else if (s === 'done') {
        if (project.value?.book.status !== 'done') void refreshProject().catch(() => {})
        void settle().catch(failSettle)
      }
    },
    { flush: 'sync' },
  )

  function failSettle(e: unknown) {
    settleError.value = e instanceof ApiError ? e.message : 'Не вдалося завантажити план'
  }

  /** Повтор після збою `settle` (кнопка «Повторити» у view). */
  async function retrySettle() {
    settleError.value = ''
    settling = null
    try {
      await settle()
    } catch (e) {
      failSettle(e)
    }
  }

  /** Приймає стан тесту (відповідь API або подія); чужий проєкт — ігнорується. */
  function acceptQuiz(id: string, q: QuizView) {
    if (projectId.value !== id) return
    quiz.value = q
    if (plan.value) plan.value.quiz = q
  }

  /** Наздоганяння: перечитує тест після розриву зв'язку й повернення вкладки. */
  async function refreshQuiz(force = false) {
    const id = projectId.value
    if (!id || (!force && quiz.value?.finished)) return
    const fresh = await api.quiz.get(id)
    acceptQuiz(id, fresh)
  }

  async function loadPlan() {
    const id = projectId.value
    if (!id) return
    const fresh = await api.plan.get(id)
    if (projectId.value !== id) return
    plan.value = fresh
    quiz.value = fresh.quiz
    // Ціль є, а генерацію ніхто не замовив: GET /quiz на сервері її стартує.
    if (fresh.goal && fresh.quiz?.status === 'idle') void refreshQuiz(true).catch(() => {})
    if (!stepInit) {
      stepInit = true
      // Перезавантаження посеред потоку: ціль уже є → не просимо її знову.
      if (fresh.goal && !fresh.needs_clarification) {
        onboardingStep.value = fresh.quiz && fresh.quiz.status !== 'idle' ? 'quiz' : 'pace'
      }
    }
  }

  /** Готова книга: довантажує план (стан тесту, ціль). Виконується один раз на проєкт. */
  function settle(): Promise<void> {
    const id = projectId.value
    if (!id) return Promise.resolve()
    if (settling?.id === id) return settling.promise
    const promise = loadPlan()
    const entry = { id, promise }
    settling = entry
    promise.catch(() => {
      if (settling === entry) settling = null
    })
    return promise
  }

  async function open(id: string) {
    if (projectId.value !== id || !session.value) reset(id)
    rememberLastProject(id)
    await refreshProject()
    if (status.value === 'done') await settle()
    else await loadPlan().catch(() => {})
  }

  function close() {
    reset(null)
  }

  async function retry() {
    const id = projectId.value
    if (!id) return
    const fresh = await api.projects.retry(id)
    if (projectId.value !== id) return
    stopSession()
    settling = null
    project.value = fresh
    initialProgress.value = progressOf(fresh)
    watched.value = true
    startSession()
  }

  async function savePrefs(patch: PlanPatch) {
    const id = projectId.value
    if (!id) return
    const saved = await api.plan.put(id, patch)
    if (projectId.value !== id) return
    plan.value = saved
  }

  async function loadRoadmap(): Promise<Roadmap | null> {
    const id = projectId.value
    if (!id) return null
    try {
      const fresh = await api.plan.roadmap(id)
      if (projectId.value !== id) return null
      roadmap.value = fresh
      goalRequired.value = false
      return fresh
    } catch (e) {
      if (e instanceof ApiError && e.code === 'quiz_active') {
        // Тест ще триває: шлях з'явиться після нього, а стан перечитуємо.
        roadmap.value = null
        await refreshQuiz(true).catch(() => {})
        return null
      }
      if (e instanceof ApiError && GOAL_CODES.includes(e.code)) {
        roadmap.value = null
        goalRequired.value = true
        goalError.value = e.message
        // Потік карток малює крок, а не екран: без цього після тесту лишилась би картка очікування.
        onboardingStep.value = 'goal'
        return null
      }
      throw e
    }
  }

  /** Зберігає ціль (працює й під час обробки) — сервер сам стартує тест. `true` — ціль прийнято. */
  async function submitGoal(goal: string): Promise<boolean> {
    const id = projectId.value
    if (!id) return false
    goalError.value = ''
    let saved: Plan
    try {
      saved = await api.plan.put(id, { goal })
    } catch (e) {
      if (!(e instanceof ApiError)) throw e
      if (projectId.value === id) goalError.value = e.message
      return false
    }
    clearGoalDraft(id)
    // Учень уже відкрив інший проєкт: його план і тест не чіпаємо.
    if (projectId.value !== id) return false
    plan.value = saved
    quiz.value = saved.quiz
    // Інша ціль — інший шлях: старий роадмап не показуємо.
    roadmap.value = null
    goalRequired.value = false
    return !saved.needs_clarification
  }

  /** Вибір відправляється; повертає лише `correct` і цитату (правильного варіанта браузер не знає). */
  async function quizAnswer(choice: number): Promise<{ correct: boolean; quote: string } | null> {
    const id = projectId.value
    const current = quiz.value?.current
    if (!id || !current) return null
    try {
      const out = await api.quiz.answer(id, current.id, choice)
      acceptQuiz(id, out.quiz)
      return { correct: out.correct, quote: out.quote }
    } catch (e) {
      // 409 no_question: питання вже не поточне — підтягуємо актуальний стан.
      if (e instanceof ApiError && e.code === 'no_question') await refreshQuiz(true).catch(() => {})
      throw e
    }
  }

  async function quizMore() {
    const id = projectId.value
    if (!id) return
    acceptQuiz(id, await api.quiz.more(id))
  }

  async function quizFinish() {
    const id = projectId.value
    if (!id) return
    const out = await api.quiz.finish(id)
    if (projectId.value !== id) return
    roadmap.value = null
    acceptQuiz(id, out)
  }

  function dismissReady() {
    readyDismissed.value = true
  }

  async function loadGraph() {
    const id = projectId.value
    if (!id) return null
    const fresh = await api.book.graph(id)
    if (projectId.value === id) graph.value = fresh
    return fresh
  }

  async function loadSkills() {
    const id = projectId.value
    if (!id) return null
    const fresh = await api.book.skills(id)
    if (projectId.value === id) skills.value = fresh
    return fresh
  }

  async function loadReport() {
    const id = projectId.value
    if (!id) return null
    const fresh = await api.book.report(id)
    if (projectId.value === id) report.value = fresh
    return fresh
  }

  return {
    projectId,
    project,
    progress,
    etaText,
    status,
    plan,
    quiz,
    quizActive,
    watched,
    onboardingStep,
    roadmap,
    graph,
    skills,
    report,
    goalError,
    settleError,
    loaded,
    hasGoal,
    screen,
    open,
    close,
    retry,
    retrySettle,
    savePrefs,
    submitGoal,
    refreshQuiz,
    quizAnswer,
    quizMore,
    quizFinish,
    dismissReady,
    loadRoadmap,
    loadGraph,
    loadSkills,
    loadReport,
  }
})

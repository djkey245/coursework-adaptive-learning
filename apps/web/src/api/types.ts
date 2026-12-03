/** Типи відповідей API. Джерела: docs/api/knowledge-v1.openapi.json, ProjectResource, PlanPayload::view. */

export interface User {
  id: number
  email: string
  name: string
}

// ── Прогрес обробки книги ───────────────────────────────────────────────────

export interface RunCounts {
  associations?: number | null
  chunks?: number | null
  prerequisites?: number | null
  skills?: number | null
  spheres?: number | null
  units?: number | null
}

export interface RunEta {
  basis?: string
  seconds_left?: number | null
  starts_in?: number | null
}

export interface RunError {
  code: string
  message: string
  retryable: boolean
  step?: string | null
}

export interface ActiveStep {
  step: string
  done?: number | null
  total?: number | null
}

export interface RunProgress {
  run_id: string
  seq: number
  at: string
  status: string
  stage?: string | null
  step_count?: number
  steps_done?: number
  active?: ActiveStep[]
  batch?: { since: string; state: string } | null
  counts?: RunCounts
  eta?: RunEta | null
  error?: RunError | null
  queue_position?: number | null
}

export interface CostEstimate {
  chars: number
  pages: number
  total_usd: number
  entity_layer_usd?: number
  tokens_by_step: Record<string, unknown>
  usd_by_step: Record<string, number>
}

// ── Проєкт ──────────────────────────────────────────────────────────────────

export type BookProfile = 'default' | 'humanities'
/** Профіль у запиті створення: `auto` — вибір на боці Python. */
export type UploadProfile = 'auto' | BookProfile

export interface ProjectBook {
  run_id: string
  profile: BookProfile
  p_humanities: number | null
  estimate: CostEstimate | null
  status: string
  /** Порожній об'єкт, поки Python не надіслав прогрес. */
  progress: RunProgress | Record<string, never>
}

export interface Project {
  id: string
  title: string
  created_at: string | null
  updated_at: string | null
  plan: { goal: string | null; has_roadmap: boolean }
  book: ProjectBook
}

// ── Граф книги ──────────────────────────────────────────────────────────────

export interface TreeNode {
  id: string
  level: number
  page_start: number
  page_end: number
  parent_id: string | null
  title: string
}

export interface SphereOut {
  id: string
  name: string
  description: string
  book_order: number
  doc_node_id: string | null
  unit_count: number
}

export interface UnitOut {
  id: string
  sphere_id: string
  chunk_id: string | null
  type: string
  text: string
  quote: string
  page_start: number
  page_end: number
}

export interface EdgeOut {
  src: string
  dst: string
  type: string
  p: number | null
}

export interface AssocOut {
  src: string
  dst: string
  type: string
}

export interface Graph {
  tree: TreeNode[]
  spheres: SphereOut[]
  units: UnitOut[]
  edges: EdgeOut[]
  associations: AssocOut[]
  entities?: { id: string; kind: string; name: string; unit_ids: string[] }[] | null
  precedes?: { src_unit: string; dst_unit: string }[] | null
}

export interface Neighbour {
  id: string
  name: string
}

export interface SphereCard {
  sphere: SphereOut
  units: UnitOut[]
  prerequisites: Neighbour[]
  dependents: Neighbour[]
}

export interface Report {
  funnel: {
    chunks: number
    pages: number
    prerequisite_candidates: number
    prerequisites: number
    spheres: number
    spheres_merged: number
    units: number
    units_rejected: number
  }
  by_section: {
    node_id: string
    title: string
    spheres: number
    units: number
    links: number
    units_per_10_pages: number
  }[]
  unit_types: Record<string, number>
  cost_usd: number
  entities: Record<string, unknown> | null
  warnings: string[]
}

// ── Навички ─────────────────────────────────────────────────────────────────

export interface SkillInfo {
  id: string
  ordinal: number
  name: string
  description: string
  sphere_ids: string[]
}

export interface SkillProgress {
  skill_id: string
  /** Частка складу навички, засвоєна зараз (0..1). */
  now: number
  /** Частка після виконання плану (0..1). */
  after: number
}

// ── План і роадмап ──────────────────────────────────────────────────────────

export interface Stage {
  index: number
  sphere_ids: string[]
  minutes: number
  title?: string
  objective?: string
  why?: string
  /** Позначки за свідченнями тесту: теми повторення й слабкі місця. */
  marks?: { review: string[]; focus: string[]; known?: string[] }
}

export interface Week {
  index: number
  minutes: number
  stage_indices: number[]
}

export interface Roadmap {
  run_id: string
  goal: string
  targets: string[]
  stages: Stage[]
  skills?: SkillProgress[]
  weeks?: Week[]
  warnings?: string[]
  total_minutes?: number
  fits_deadline?: boolean | null
  /** Підсумок тесту рівня; `null`/відсутній — свідчень немає. */
  mastery?: Mastery | null
}

export interface Mastery {
  known: string[]
  review: string[]
  focus: string[]
  answered: number
  unresolved: number
}

export interface Overrides {
  known?: string[]
  unknown?: string[]
  included?: string[]
  excluded?: string[]
  extra_edges?: unknown[][]
  removed_edges?: unknown[][]
  history?: Record<string, unknown>[]
  goal?: string | null
  hours_per_week?: number | null
  deadline?: string | null
}

/** Питання тесту без `correct_index` і `anchor`: правильну відповідь оцінює Laravel. */
export interface QuizQuestion {
  id: string
  section: string
  stem: string
  options: string[]
}

export interface QuizAnswered extends QuizQuestion {
  choice: number
  correct: boolean
  quote: string
}

/** Стан генерації питань: `idle` — ще не замовляли, `not_ready` — чекаємо дерево книги. */
export type QuizStatus = 'idle' | 'generating' | 'ready' | 'not_ready' | 'failed' | 'unavailable'

export interface QuizView {
  status: QuizStatus
  budget: number | null
  /** Скільки питань обов'язкові; додаткові — лише поки книга обробляється (ADR-0026). */
  required: number | null
  extended: number
  finished: boolean
  answered: QuizAnswered[]
  current: QuizQuestion | null
  remaining_in_budget: number
}

export interface QuizAnswerOut {
  correct: boolean
  quote: string
  quiz: QuizView
}

export type Purpose = 'exam' | 'work' | 'interest' | 'other'
/** Самооцінка знайомства з темою книги з онбордингу. */
export type SelfLevel = 'novice' | 'some' | 'confident'

/** Розділ першого рівня зі змісту книги; `anchor` Python перетворює на теми. */
export interface BookChapter {
  anchor: string
  title: string
}

export interface ChaptersOut {
  status: 'ok' | 'not_ready'
  chapters: BookChapter[]
}

export interface Plan {
  goal: string | null
  purpose: Purpose | null
  hours_per_week: number | null
  /** Y-m-d */
  deadline: string | null
  targets: string[]
  needs_clarification: boolean
  self_level: SelfLevel | null
  /** Якорі розділів, які учень назвав відомими. */
  known_sections: string[]
  overrides: Overrides
  quiz: QuizView | null
}

export interface PlanPatch {
  goal?: string
  purpose?: Purpose | null
  hours_per_week?: number
  deadline?: string | null
  self_level?: SelfLevel | null
  known_sections?: string[]
}

// ── Перевірка себе за темою ────────────────────────────────────────────────────

export interface TopicCheckQuestion {
  id: string
  stem: string
  options: string[]
  choice: number | null
  correct: boolean | null
}

/** Висновок: `known` — знаєте, `review` — варто повторити, `focus` — слабке місце. */
export type TopicVerdict = 'known' | 'review' | 'focus'

export interface TopicCheck {
  id: string
  sphere_id: string
  questions: TopicCheckQuestion[]
  result: { correct: number; total: number; verdict: TopicVerdict } | null
}

export interface TopicCheckAnswer {
  correct: boolean
  quote: string
  page_start: number
  page_end: number
  check: TopicCheck
}

/** Сторінки книги для читалки (нумерація файлу з 1; в EPUB сторінка — розділ). */
export interface BookPages {
  format: 'pdf' | 'epub'
  page_count: number
  start: number
  end: number
  pages: { page_no: number; text: string }[]
}

/** Чисті функції моделі прогресу обробки книги: порядок подій, рядки кроків, ETA. */
import type { RunProgress } from '@/api/types'

export type LineState = 'done' | 'active' | 'todo'
export interface StepLine {
  label: string
  state: LineState
}

const LABELS = [
  'Читаю книгу й зміст',
  'Ділю текст на фрагменти',
  'Знаходжу теми й ідеї',
  'Звіряю ідеї з текстом',
  "Шукаю зв'язки між темами",
  'Складаю шлях',
] as const

/** Рядок мокапу для кроку конвеєра (`STAGE_OF_STEP` у services/knowledge/src/al/progress.py). */
const LINE_OF_STEP: Record<string, number> = {
  ingest: 0,
  tree: 0,
  chunk_index: 1,
  chunk_embed: 1,
  extract: 2,
  normalize: 2,
  ground: 3,
  entities: 3,
  bind: 4,
  edges: 4,
  validate: 4,
  associate: 4,
  skills: 4,
}

const LINE_OF_STAGE: Record<string, number> = {
  structure: 0,
  knowledge: 2,
  evidence: 3,
  links: 4,
}

/** Повертає `next` лише якщо його `seq` більший; застарілі й дубльовані події ігноруються. */
export function applyProgress(current: RunProgress | null, next: RunProgress): RunProgress {
  return current && next.seq <= current.seq ? current : next
}

function currentLine(p: RunProgress): number {
  const lines = (p.active ?? [])
    .map((a) => LINE_OF_STEP[a.step])
    .filter((n): n is number => n !== undefined)
  if (lines.length) return Math.min(...lines)
  return p.stage ? (LINE_OF_STAGE[p.stage] ?? -1) : -1
}

export function stepLines(p: RunProgress): StepLine[] {
  if (p.status === 'done') return LABELS.map((label) => ({ label, state: 'done' }))
  const cur = currentLine(p)
  // Останній рядок («Складаю шлях») стає done лише разом зі статусом done.
  return LABELS.map((label, i) => ({
    label,
    state: i < cur ? 'done' : i === cur ? 'active' : 'todo',
  }))
}

/** «≈ 2 хв 20 с» без префікса: секунди відкидаються від години, нульові частини пропускаються. */
export function formatDuration(totalSeconds: number): string {
  const s = Math.max(0, Math.ceil(totalSeconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  const sec = s % 60
  const parts: string[] = []
  if (h) parts.push(`${h} год`)
  if (m) parts.push(`${m} хв`)
  if (sec && !h) parts.push(`${sec} с`)
  return parts.length ? parts.join(' ') : '0 с'
}

function elapsedSince(iso: string, now: number): number {
  const t = Date.parse(iso)
  return Number.isNaN(t) ? 0 : Math.max(0, (now - t) / 1000)
}

const IDLE_STAGE = 'Готуємося до обробки'

/** Назва активного етапу (рядок `LABELS`); без прогресу чи активного кроку — «Готуємося…». */
export function stageLabel(p: RunProgress | null): string {
  if (!p) return IDLE_STAGE
  if (p.status === 'done') return 'Книгу оброблено'
  const line = currentLine(p)
  return line >= 0 ? LABELS[line] : IDLE_STAGE
}

/**
 * Згладжує стрибки оцінки вгору: приріст до 15 % ігнорується (лишається попереднє значення),
 * зменшення й великі зміни проходять як є.
 */
export function smoothEta(prevLeft: number | null, nextLeft: number): number {
  if (prevLeft !== null && nextLeft > prevLeft && nextLeft <= prevLeft * 1.15) return prevLeft
  return nextLeft
}

/** Скільки секунд лишилось за оцінкою події на момент `now`; `null` — оцінки немає. */
export function secondsLeft(p: RunProgress, now: number): number | null {
  const eta = p.eta
  if (!eta || typeof eta.seconds_left !== 'number') return null
  return eta.seconds_left - elapsedSince(p.at, now)
}

/**
 * Підпис часу в рядку прогресу; `now` — мс (`Date.now()`), відлік іде від `p.at`.
 * Поки обробка триває, не порожній, якщо відомий `startedAt` (ISO першої події чи `created_at`).
 */
export function etaText(p: RunProgress, now: number, startedAt?: string | null): string {
  if (p.status === 'done' || p.status === 'failed') return ''
  const eta = p.eta
  const elapsed = () => (startedAt ? `минуло ${formatDuration(elapsedSince(startedAt, now))}` : '')

  if (p.status === 'pending') {
    if (eta && typeof eta.starts_in === 'number') {
      const left = eta.starts_in - elapsedSince(p.at, now)
      if (left > 0) return `Почнемо через ${formatDuration(left)}`
    }
    if (p.queue_position) return `У черзі: ${p.queue_position}-а`
    return elapsed()
  }
  if (eta?.basis === 'batch_unknown') {
    const waited = p.batch?.since ? elapsedSince(p.batch.since, now) : 0
    // Секунди в очікуванні моделі шуму не додають: від хвилини показуємо хвилини.
    return waited >= 60
      ? `Чекаємо на модель · ${formatDuration(Math.floor(waited / 60) * 60)}`
      : 'Чекаємо на модель'
  }
  const left = secondsLeft(p, now)
  if (left === null) return elapsed()
  if (eta?.basis === 'batch') {
    // Batch API: оцінка з типовою тривалістю задачі; після неї просто чекаємо.
    return left > 0 ? `Чекаємо на модель · ≈ ${formatDuration(left)}` : 'Чекаємо на модель'
  }
  return left > 0 ? `≈ ${formatDuration(left)}` : 'Майже готово'
}

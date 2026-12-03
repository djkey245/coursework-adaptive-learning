import { describe, expect, it, vi } from 'vitest'
import { effectScope, ref } from 'vue'
import type { RunProgress } from '@/api/types'

vi.mock('@/realtime/echo', () => ({
  onReconnect: vi.fn(() => () => {}),
  subscribeProject: vi.fn(() => () => {}),
}))

import { useCountdown } from './useProgress'
import { applyProgress, etaText, smoothEta, stageLabel, stepLines } from './steps'

const AT = '2026-11-30T10:00:00Z'
const t0 = Date.parse(AT)

function prog(over: Partial<RunProgress> = {}): RunProgress {
  return { run_id: 'r', seq: 1, at: AT, status: 'running', ...over }
}

describe('applyProgress', () => {
  it('ignores stale and duplicate seq', () => {
    const cur = prog({ seq: 5 })
    expect(applyProgress(cur, prog({ seq: 4 }))).toBe(cur)
    expect(applyProgress(cur, prog({ seq: 5, steps_done: 9 }))).toBe(cur)
    const next = prog({ seq: 6 })
    expect(applyProgress(cur, next)).toBe(next)
    expect(applyProgress(null, next)).toBe(next)
  })
})

describe('stepLines', () => {
  it('marks earlier lines done and current active', () => {
    const lines = stepLines(prog({ active: [{ step: 'ground' }] }))
    expect(lines.map((l) => l.state)).toEqual(['done', 'done', 'done', 'active', 'todo', 'todo'])
    expect(lines[0].label).toBe('Читаю книгу й зміст')
    expect(lines[5].label).toBe('Складаю шлях')
  })

  it('marks everything done only at status done', () => {
    expect(stepLines(prog({ status: 'done' })).every((l) => l.state === 'done')).toBe(true)
    expect(stepLines(prog({ active: [{ step: 'skills' }] }))[5].state).toBe('todo')
  })

  it('tolerates counts null and missing stage', () => {
    const lines = stepLines(prog({ status: 'pending', counts: null as never, stage: undefined }))
    expect(lines.map((l) => l.state)).toEqual(Array(6).fill('todo'))
  })

  it('falls back to stage for unknown steps and empty active', () => {
    const unknown = stepLines(prog({ active: [{ step: 'novel' }], stage: 'knowledge' }))
    expect(unknown[2].state).toBe('active')
    const byStage = stepLines(prog({ active: [], stage: 'links' }))
    expect(byStage[4].state).toBe('active')
  })
})

describe('etaText', () => {
  it('counts down observed seconds_left from event time', () => {
    const p = prog({ eta: { basis: 'observed', seconds_left: 140 } })
    expect(etaText(p, t0)).toBe('≈ 2 хв 20 с')
    expect(etaText(p, t0 + 100_000)).toBe('≈ 40 с')
    expect(etaText(p, t0 + 140_000)).toBe('Майже готово')
    expect(etaText(p, t0 + 500_000)).toBe('Майже готово')
  })

  it('formats hours', () => {
    expect(etaText(prog({ eta: { basis: 'estimate', seconds_left: 3900 } }), t0)).toBe(
      '≈ 1 год 5 хв',
    )
  })

  it('pending shows start countdown', () => {
    const p = prog({
      status: 'pending',
      eta: { basis: 'estimate', starts_in: 90, seconds_left: null },
    })
    expect(etaText(p, t0)).toBe('Почнемо через 1 хв 30 с')
  })

  it('batch basis counts down with a waiting label', () => {
    const p = prog({ status: 'waiting', eta: { basis: 'batch', seconds_left: 150 } })
    expect(etaText(p, t0 + 30_000)).toBe('Чекаємо на модель · ≈ 2 хв')
    expect(etaText(p, t0 + 200_000)).toBe('Чекаємо на модель')
  })

  it('batch_unknown shows waiting time from batch.since', () => {
    const p = prog({
      eta: { basis: 'batch_unknown', seconds_left: null },
      batch: { since: '2026-11-30T09:57:00Z', state: 'running' },
    })
    expect(etaText(p, t0)).toBe('Чекаємо на модель · 3 хв')
  })

  it('is empty for null eta', () => {
    expect(etaText(prog({ eta: null }), t0)).toBe('')
    expect(etaText(prog({ eta: { basis: 'estimate', seconds_left: null } }), t0)).toBe('')
  })
})

describe('etaText: завжди час, поки обробка триває', () => {
  it('без eta показує «минуло» від startedAt', () => {
    const p = prog({ eta: null })
    expect(etaText(p, t0 + 12_000, AT)).toBe('минуло 12 с')
    expect(etaText(prog(), t0 + 75_000, AT)).toBe('минуло 1 хв 15 с')
  })

  it('без eta й без startedAt лишається порожнім', () => {
    expect(etaText(prog({ eta: null }), t0)).toBe('')
  })

  it('pending без starts_in показує позицію в черзі', () => {
    const p = prog({ status: 'pending', queue_position: 2, eta: null })
    expect(etaText(p, t0, AT)).toBe('У черзі: 2-а')
    const late = prog({
      status: 'pending',
      queue_position: 2,
      eta: { basis: 'estimate', starts_in: 10, seconds_left: null },
    })
    expect(etaText(late, t0 + 60_000, AT)).toBe('У черзі: 2-а')
  })

  it('done і failed — порожньо', () => {
    expect(etaText(prog({ status: 'done' }), t0, AT)).toBe('')
    expect(etaText(prog({ status: 'failed' }), t0, AT)).toBe('')
  })
})

describe('smoothEta', () => {
  it('невеликий стрибок угору (≤15 %) гасить, решту пропускає', () => {
    expect(smoothEta(100, 110)).toBe(100)
    expect(smoothEta(100, 130)).toBe(130)
    expect(smoothEta(100, 80)).toBe(80)
    expect(smoothEta(null, 50)).toBe(50)
  })
})

describe('stageLabel', () => {
  it('назва активного рядка, готово, ще немає прогресу', () => {
    expect(stageLabel(prog({ active: [{ step: 'extract' }] as RunProgress['active'] }))).toBe(
      'Знаходжу теми й ідеї',
    )
    expect(stageLabel(prog({ status: 'done' }))).toBe('Книгу оброблено')
    expect(stageLabel(prog())).toBe('Готуємося до обробки')
    expect(stageLabel(null)).toBe('Готуємося до обробки')
  })
})

describe('useCountdown', () => {
  it('гасить дрібні стрибки ETA угору між подіями', () => {
    vi.useFakeTimers()
    vi.setSystemTime(t0)
    const scope = effectScope()
    const p = ref<RunProgress | null>(prog({ eta: { basis: 'observed', seconds_left: 100 } }))
    const cd = scope.run(() => useCountdown(p))!
    expect(cd.text.value).toBe('≈ 1 хв 40 с')
    p.value = prog({ seq: 2, at: AT, eta: { basis: 'observed', seconds_left: 110 } })
    expect(cd.text.value).toBe('≈ 1 хв 40 с')
    scope.stop()
    vi.useRealTimers()
  })

  it('використовує startedAt, коли ETA немає', () => {
    vi.useFakeTimers()
    vi.setSystemTime(t0 + 30_000)
    const scope = effectScope()
    const p = ref<RunProgress | null>(prog({ eta: null }))
    const cd = scope.run(() => useCountdown(p, ref(AT)))!
    expect(cd.text.value).toBe('минуло 30 с')
    scope.stop()
    vi.useRealTimers()
  })
})

describe('useCountdown (базово)', () => {
  it('ticks every second and updates the text', () => {
    vi.useFakeTimers()
    vi.setSystemTime(t0)
    const scope = effectScope()
    const p = ref<RunProgress | null>(prog({ eta: { basis: 'observed', seconds_left: 140 } }))
    const cd = scope.run(() => useCountdown(p))!
    expect(cd.text.value).toBe('≈ 2 хв 20 с')
    vi.advanceTimersByTime(100_000)
    expect(cd.text.value).toBe('≈ 40 с')
    scope.stop()
    vi.advanceTimersByTime(60_000)
    expect(cd.text.value).toBe('≈ 40 с')
    vi.useRealTimers()
  })
})

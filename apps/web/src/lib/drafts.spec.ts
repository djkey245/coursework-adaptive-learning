import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearGoalDraft, getBefore, getGoalDraft, setBefore, setGoalDraft } from './drafts'

afterEach(() => {
  vi.restoreAllMocks()
  localStorage.clear()
})

describe('drafts', () => {
  it('зберігає й повертає чернетку цілі за ключем проєкту', () => {
    setGoalDraft('p1', 'Підготуватись до іспиту')
    expect(localStorage.getItem('al:goal:p1')).toBe('Підготуватись до іспиту')
    expect(getGoalDraft('p1')).toBe('Підготуватись до іспиту')
    expect(getGoalDraft('p2')).toBeNull()
    clearGoalDraft('p1')
    expect(getGoalDraft('p1')).toBeNull()
  })

  it('порожня чернетка видаляє ключ', () => {
    setGoalDraft('p1', 'x')
    setGoalDraft('p1', '  ')
    expect(getGoalDraft('p1')).toBeNull()
  })

  it('before-хвилини: число за ключем проєкту', () => {
    expect(getBefore('p1')).toBeNull()
    setBefore('p1', 2820)
    expect(localStorage.getItem('al:before:p1')).toBe('2820')
    expect(getBefore('p1')).toBe(2820)
  })

  it('битий запис before ігнорується', () => {
    localStorage.setItem('al:before:p1', 'abc')
    expect(getBefore('p1')).toBeNull()
  })

  it('переживає виняток localStorage', () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('denied')
    })
    vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
      throw new Error('denied')
    })
    expect(getGoalDraft('p1')).toBeNull()
    expect(getBefore('p1')).toBeNull()
    expect(() => setGoalDraft('p1', 'x')).not.toThrow()
    expect(() => clearGoalDraft('p1')).not.toThrow()
    expect(() => setBefore('p1', 10)).not.toThrow()
  })
})

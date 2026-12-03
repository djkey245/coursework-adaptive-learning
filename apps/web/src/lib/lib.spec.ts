import { describe, expect, it } from 'vitest'
import { coverColor, minutesText } from './format'
import { plural } from './plural'

describe('plural', () => {
  it.each([
    [1, '1 тема'],
    [2, '2 теми'],
    [5, '5 тем'],
    [11, '11 тем'],
    [21, '21 тема'],
    [22, '22 теми'],
    [112, '112 тем'],
  ])('%i → %s', (n, text) => {
    expect(plural(n, 'тема', 'теми', 'тем')).toBe(text)
  })
})

describe('minutesText', () => {
  it('без «≈» за вимогою', () => expect(minutesText(200, false)).toBe('3 год 20 хв'))
  it('години й хвилини', () => expect(minutesText(200)).toBe('≈ 3 год 20 хв'))
  it('рівні години', () => expect(minutesText(120)).toBe('≈ 2 год'))
  it('менше години', () => expect(minutesText(45)).toBe('≈ 45 хв'))
  it('нуль і дробове округлюється', () => {
    expect(minutesText(0)).toBe('≈ 0 хв')
    expect(minutesText(59.6)).toBe('≈ 1 год')
  })
})

describe('coverColor', () => {
  it('стабільний для того ж id', () => {
    expect(coverColor('abc')).toEqual(coverColor('abc'))
  })
  it('дає різні пари для різних id', () => {
    const set = new Set(Array.from({ length: 40 }, (_, i) => coverColor(`p${i}`).bg))
    expect(set.size).toBeGreaterThan(3)
    expect(set.size).toBeLessThanOrEqual(8)
  })
})

import { describe, expect, it } from 'vitest'
import { pageCount, rangesText, readingRanges } from './pages'

const s = (a: number, b: number) => ({ page_start: a, page_end: b })

describe('readingRanges', () => {
  it('зливає перекриті й сусідні сторінки, сортує', () => {
    const r = readingRanges([s(40, 40), s(12, 13), s(14, 15), s(17, 17), s(13, 14)])
    expect(r).toEqual([
      [12, 17],
      [40, 40],
    ])
    expect(rangesText(r)).toBe('с. 12–17, 40')
    expect(pageCount(r)).toBe(7)
  })

  it('порожні й биті діапазони відкидаються', () => {
    expect(readingRanges([s(0, 0), s(5, 3)])).toEqual([])
    expect(rangesText([])).toBe('')
  })
})

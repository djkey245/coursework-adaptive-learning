import { describe, expect, it } from 'vitest'
import { countLines } from './counts'

describe('countLines', () => {
  it('український відмінок і порядок рядків', () => {
    expect(
      countLines({
        chunks: 1,
        spheres: 2,
        units: 5,
        prerequisites: 3,
        associations: 4,
        skills: 21,
      }),
    ).toEqual(['1 фрагмент', '2 теми', '5 ідей', "7 зв'язків", '21 навичка'])
  })

  it('показує лише наявні ключі, null пропускає', () => {
    expect(countLines({ chunks: 12, spheres: null, units: undefined })).toEqual(['12 фрагментів'])
  })

  it("зв'язки: достатньо одного з двох ключів", () => {
    expect(countLines({ associations: 2 })).toEqual(["2 зв'язки"])
    expect(countLines({ prerequisites: 11 })).toEqual(["11 зв'язків"])
  })

  it('порожні лічильники → порожній список', () => {
    expect(countLines(undefined)).toEqual([])
    expect(countLines({})).toEqual([])
  })
})

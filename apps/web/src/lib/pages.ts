/** Діапазон сторінок книги (нумерація файлу, з 1). */
export interface PageSpan {
  page_start: number
  page_end: number
}

/**
 * Зводить сторінки ідей теми в діапазони для читання: перекриті й сусідні (через ≤ `gap`
 * сторінок) зливаються, бо читати їх однаково підряд.
 */
export function readingRanges(spans: PageSpan[], gap = 1): [number, number][] {
  const sorted = spans
    .filter((s) => s.page_start > 0 && s.page_end >= s.page_start)
    .map((s): [number, number] => [s.page_start, s.page_end])
    .sort((a, b) => a[0] - b[0] || a[1] - b[1])
  const out: [number, number][] = []
  for (const [a, b] of sorted) {
    const last = out[out.length - 1]
    if (last && a <= last[1] + gap + 1) last[1] = Math.max(last[1], b)
    else out.push([a, b])
  }
  return out
}

/** «с. 12–15, 40» */
export function rangesText(ranges: [number, number][]): string {
  if (!ranges.length) return ''
  return 'с. ' + ranges.map(([a, b]) => (a === b ? `${a}` : `${a}–${b}`)).join(', ')
}

/** Скільки сторінок разом у діапазонах. */
export function pageCount(ranges: [number, number][]): number {
  return ranges.reduce((n, [a, b]) => n + b - a + 1, 0)
}

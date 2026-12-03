/** Число з формою слова за українськими правилами: 1 тема, 2 теми, 5 тем, 11 тем, 21 тема. */
export function plural(n: number, one: string, few: string, many: string): string {
  const m = n % 10
  const h = n % 100
  const word = m === 1 && h !== 11 ? one : m >= 2 && m <= 4 && (h < 12 || h > 14) ? few : many
  return `${n} ${word}`
}

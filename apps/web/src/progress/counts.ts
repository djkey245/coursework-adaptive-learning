/** Підписи лічильників обробки: показуємо лише ключі, що вже прийшли. */
import type { RunCounts } from '@/api/types'
import { plural } from '@/lib/plural'

const has = (n: number | null | undefined): n is number => typeof n === 'number'

export function countLines(counts: RunCounts | undefined): string[] {
  if (!counts) return []
  const lines: string[] = []
  if (has(counts.chunks)) lines.push(plural(counts.chunks, 'фрагмент', 'фрагменти', 'фрагментів'))
  if (has(counts.spheres)) lines.push(plural(counts.spheres, 'тема', 'теми', 'тем'))
  if (has(counts.units)) lines.push(plural(counts.units, 'ідея', 'ідеї', 'ідей'))
  if (has(counts.prerequisites) || has(counts.associations)) {
    const links =
      (has(counts.prerequisites) ? counts.prerequisites : 0) +
      (has(counts.associations) ? counts.associations : 0)
    lines.push(plural(links, "зв'язок", "зв'язки", "зв'язків"))
  }
  if (has(counts.skills)) lines.push(plural(counts.skills, 'навичка', 'навички', 'навичок'))
  return lines
}

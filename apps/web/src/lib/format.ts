/** «≈ 3 год 20 хв»: тривалість у хвилинах для підписів до шляху. */
export function minutesText(min: number, approx = true): string {
  const mark = approx ? '≈ ' : ''
  const total = Math.max(0, Math.round(min))
  const h = Math.floor(total / 60)
  const m = total % 60
  if (!h) return `${mark}${m} хв`
  return m ? `${mark}${h} год ${m} хв` : `${mark}${h} год`
}

/** Приглушені пари «фон / текст» для типографічних обкладинок (з мокапу E, розширені до 8). */
const COVERS = [
  { bg: '#27414F', fg: '#E8EEF1' },
  { bg: '#5A3F33', fg: '#F4ECE6' },
  { bg: '#2F4A3B', fg: '#E6F0EA' },
  { bg: '#46405F', fg: '#ECEBF4' },
  { bg: '#6A5226', fg: '#F6EFDF' },
  { bg: '#4F3340', fg: '#F3E8EE' },
  { bg: '#334A5E', fg: '#E7EEF5' },
  { bg: '#4A4A2C', fg: '#F1F1E2' },
] as const

/** Детермінований колір обкладинки за id проєкту. */
export function coverColor(id: string): { bg: string; fg: string } {
  let h = 7
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) >>> 0
  return COVERS[h % COVERS.length]
}

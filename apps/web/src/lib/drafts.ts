/** Чернетки проєкту в `localStorage`: ціль, введена до `done`, і «до»-тривалість шляху. Збій сховища не фатальний. */

const goalKey = (id: string) => `al:goal:${id}`
const beforeKey = (id: string) => `al:before:${id}`

function read(key: string): string | null {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key: string, value: string | null): void {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, value)
  } catch {
    // Сховище недоступне: чернетка просто не збережеться.
  }
}

export function getGoalDraft(id: string): string | null {
  return read(goalKey(id))
}

/** Порожній рядок прибирає чернетку. */
export function setGoalDraft(id: string, text: string): void {
  write(goalKey(id), text.trim() ? text : null)
}

export function clearGoalDraft(id: string): void {
  write(goalKey(id), null)
}

/** Тривалість шляху (хв) до першої відповіді воронки; `null`, якщо не збережено. */
export function getBefore(id: string): number | null {
  const raw = read(beforeKey(id))
  if (raw === null) return null
  const n = Number(raw)
  return Number.isFinite(n) ? n : null
}

export function setBefore(id: string, minutes: number): void {
  write(beforeKey(id), String(minutes))
}

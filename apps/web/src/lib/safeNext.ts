/** Лише шлях усередині застосунку: починається з `/`, але не з `//` (інакше — на головну). */
export function safeNext(next: unknown): string {
  return typeof next === 'string' && next.startsWith('/') && !next.startsWith('//') ? next : '/'
}

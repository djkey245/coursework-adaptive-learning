import type { Graph, SphereOut, Stage, TreeNode } from '@/api/types'

const UNAMBIGUOUS_PREFIX =
  /^(?:глава|розділ|раздел|підрозділ|подраздел|параграф|додаток|приложение|chapter|appendix)(?:\s+(?:\d+(?:\.\d+)*|[ivxlcdm]+(?=$|[\s.:;—–-])|[a-zа-яіїєґ](?=$|[\s.:;—–-])))?(?:[\s.:;—–-]+|$)/i
const NUMBERED_PREFIX =
  /^(?:частина|часть|тема|модуль|блок|урок|заняття|занятие|part|section|unit|module|lesson)\s+(?:\d+(?:\.\d+)*|[ivxlcdm]+(?=$|[\s.:;—–-])|[a-zа-яіїєґ](?=$|[\s.:;—–-]))(?:[\s.:;—–-]+|$)/i
const LEADING_NUM = /^(?:\d+\.\d+(?:\.\d+)*|\d+[.):—–-]|[ivxlcdm]+[.):—–-])\s*/i
const LEGACY_PART = /\s*[·,]\s*частина\s+\d+\s*$/i

/** Прибирає структурні префікси («Глава N», «Часть I», «Розділ N», «Unit N») і «· частина N». */
export function cleanStageTitle(raw: string): string {
  let t = raw.trim().replace(/\s+/g, ' ').replace(LEGACY_PART, '').trim()
  while (t) {
    let next = t.replace(UNAMBIGUOUS_PREFIX, '')
    if (next === t) next = t.replace(NUMBERED_PREFIX, '')
    if (next === t) next = t.replace(LEADING_NUM, '')
    next = next.trim()
    if (next === t) break
    t = next
  }
  if (!t) return ''
  return t[0].toUpperCase() + t.slice(1)
}

/** Назва етапу з перших 1–2 тем усередині. */
function spheresTitle(spheres: Map<string, SphereOut>, ids: string[], limit = 2): string {
  return ids
    .map((id) => spheres.get(id)?.name.trim() ?? '')
    .filter(Boolean)
    .slice(0, limit)
    .join(', ')
}

/** Назва вузла дерева; якщо порожня — найближчого непорожнього предка. */
function nodeTitle(byId: Map<string, TreeNode>, nodeId: string | null): string | null {
  const seen = new Set<string>()
  let cur = nodeId ? byId.get(nodeId) : undefined
  while (cur && !seen.has(cur.id)) {
    seen.add(cur.id)
    if (cur.title.trim()) return cur.title.trim()
    cur = cur.parent_id ? byId.get(cur.parent_id) : undefined
  }
  return null
}

/** Назви етапів для UI: без «Глава N» / «частина N»; розбиті розділи беруть назви тем усередині. */
export function stageTitles(stages: Stage[], graph: Graph): string[] {
  const spheres = new Map(graph.spheres.map((s) => [s.id, s]))
  const byId = new Map(graph.tree.map((n) => [n.id, n]))
  const base = stages.map((stage, i) => {
    const clean = stage.title ? cleanStageTitle(stage.title) : ''
    if (clean) return clean
    const first = spheres.get(stage.sphere_ids[0] ?? '')
    const fromTree = cleanStageTitle(nodeTitle(byId, first?.doc_node_id ?? null) ?? '')
    if (fromTree) return fromTree
    return spheresTitle(spheres, stage.sphere_ids) || `Етап ${i + 1}`
  })

  const out = [...base]
  for (let i = 0; i < base.length; ) {
    let end = i
    while (end + 1 < base.length && base[end + 1] === base[i]) end++
    if (end > i) {
      const inner = stages.slice(i, end + 1).map((s) => spheresTitle(spheres, s.sphere_ids))
      const distinct = inner.every(Boolean) && new Set(inner).size === inner.length
      for (let k = i; k <= end; k++) {
        out[k] = distinct ? inner[k - i] : `${base[i]}, частина ${k - i + 1}`
      }
    }
    i = end + 1
  }
  return out
}

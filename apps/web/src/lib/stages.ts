import type { Graph, Stage, TreeNode } from '@/api/types'

const GENERIC = /^розділ\s+\d+\.?$/i

function usable(title: string | undefined): title is string {
  return !!title && !!title.trim() && !GENERIC.test(title.trim())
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

/** Назви етапів для UI: службові заголовки («РОЗДІЛ 1», порожні) замінюються назвою параграфа. */
export function stageTitles(stages: Stage[], graph: Graph): string[] {
  const spheres = new Map(graph.spheres.map((s) => [s.id, s]))
  const byId = new Map(graph.tree.map((n) => [n.id, n]))
  const base = stages.map((stage, i) => {
    if (usable(stage.title)) return stage.title.trim()
    const first = spheres.get(stage.sphere_ids[0] ?? '')
    return nodeTitle(byId, first?.doc_node_id ?? null) ?? `Етап ${i + 1}`
  })
  // Серія однакових сусідніх назв нумерується: «…, частина 1», «…, частина 2».
  return base.map((title, i) => {
    let start = i
    while (start > 0 && base[start - 1] === title) start--
    let end = i
    while (end < base.length - 1 && base[end + 1] === title) end++
    return end === start ? title : `${title}, частина ${i - start + 1}`
  })
}

<script setup lang="ts">
import { computed } from 'vue'
import { edgePath, PH, type BoardEdge, type Point } from '@/lib/boardLayout'

const props = defineProps<{
  pos: Map<string, Point>
  edges: BoardEdge[]
  pw: number
  width: number
  height: number
  /** Є сфокусована картка: показано лише її ребра, повною непрозорістю. */
  focused: boolean
  /**
   * Шар над темами: ті самі лінії, але напівпрозорі, без стрілок. Лінію над темою видно,
   * текст теми лишається читабельним; поза темами шари збігаються.
   */
  overlay?: boolean
}>()

const OVERLAY = 0.3
const opacity = computed(() => (props.focused ? 1 : 0.35) * (props.overlay ? OVERLAY : 1))

// Координати беруться з розкладки, а не з DOM: ребра не залежать від масштабу й прокрутки.
const paths = computed(() =>
  props.edges.flatMap((e) => {
    const a = props.pos.get(e.src)
    const b = props.pos.get(e.dst)
    return a && b ? [{ ...e, d: edgePath(a, b, props.pw, PH) }] : []
  }),
)
</script>

<template>
  <svg
    class="mp-edges"
    :class="{ top: overlay }"
    :width="width"
    :height="height"
    aria-hidden="true"
  >
    <defs v-if="!overlay">
      <marker
        v-for="k in ['prerequisite', 'encompasses']"
        :id="`mp-arr-${k}`"
        :key="k"
        :class="`mp-arr ${k}`"
        viewBox="0 0 10 10"
        refX="9"
        refY="5"
        markerWidth="7"
        markerHeight="7"
        orient="auto"
      >
        <path d="M0,1 L9,5 L0,9 z" />
      </marker>
    </defs>
    <path
      v-for="(e, i) in paths"
      :key="`${e.kind}-${e.src}-${e.dst}-${i}`"
      :class="['mp-edge', e.kind, { on: focused }]"
      :d="e.d"
      :marker-end="
        !overlay && focused && e.kind !== 'association' ? `url(#mp-arr-${e.kind})` : undefined
      "
      :opacity="opacity"
      :data-test="overlay ? undefined : 'map-edge'"
    />
  </svg>
</template>

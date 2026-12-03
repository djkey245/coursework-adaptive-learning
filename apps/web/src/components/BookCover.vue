<script setup lang="ts">
import { computed } from 'vue'
import { coverColor } from '@/lib/format'

const props = defineProps<{ id: string; title: string; size?: 'l' | 's' }>()
const style = computed(() => {
  const c = coverColor(props.id)
  return { '--cv': c.bg, '--cvf': c.fg }
})
</script>

<template>
  <div class="c-cover" :class="size" :style="style" aria-hidden="true">
    <span>{{ title }}</span>
  </div>
</template>

<style>
/* Типографічна обкладинка: колір із id, щоб книги розрізнялись без зображень. */
.c-cover {
  --w: 72px;
  position: relative;
  flex: none;
  width: var(--w);
  aspect-ratio: 3 / 4;
  border-radius: 4px 8px 8px 4px;
  background: var(--cv);
  color: var(--cvf);
  padding: calc(var(--w) * 0.12) calc(var(--w) * 0.1) 0 calc(var(--w) * 0.16);
  overflow: hidden;
  box-shadow:
    0 1px 2px rgba(0, 0, 0, 0.12),
    0 6px 16px rgba(0, 0, 0, 0.1);
}
.c-cover::before {
  content: '';
  position: absolute;
  inset: 0 auto 0 0;
  width: calc(var(--w) * 0.06);
  background: rgba(255, 255, 255, 0.14);
}
.c-cover span {
  display: -webkit-box;
  -webkit-line-clamp: 5;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  font: 600 calc(var(--w) * 0.13) / 1.2 var(--e-serif);
}
.c-cover.l {
  --w: 132px;
}
.c-cover.s {
  --w: 48px;
}
.c-cover.s span {
  display: none;
}
</style>

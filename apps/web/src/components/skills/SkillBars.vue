<script setup lang="ts">
import type { SkillProgress } from '@/api/types'

defineProps<{ progress: SkillProgress }>()

const pct = (x: number) => Math.round(x * 100)
</script>

<template>
  <div class="sk-bars" data-test="skill-bars">
    <span>Зараз</span>
    <span class="e-track"><i :style="{ width: `${pct(progress.now)}%` }" /></span>
    <b>{{ pct(progress.now) }}%</b>
    <span>Після шляху</span>
    <span class="e-track after"><i :style="{ width: `${pct(progress.after)}%` }" /></span>
    <b>{{ pct(progress.after) }}%</b>
  </div>
</template>

<style>
.sk-bars {
  display: grid;
  grid-template-columns: auto 1fr 3.2em;
  align-items: center;
  gap: 8px 12px;
  font-size: 14px;
  color: var(--e-ink-2);
}
.sk-bars b {
  text-align: right;
  font-weight: 600;
  color: var(--e-ink);
}
.sk-bars .e-track.after > i {
  opacity: 0.5;
}
</style>

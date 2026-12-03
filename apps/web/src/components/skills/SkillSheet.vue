<script setup lang="ts">
import type { SkillInfo, SkillProgress } from '@/api/types'
import { plural } from '@/lib/plural'
import SkillBars from './SkillBars.vue'
import type { SkillTopic } from './SkillCard.vue'

defineProps<{
  skill: SkillInfo
  progress: SkillProgress | null
  topics: SkillTopic[]
}>()
const emit = defineEmits<{ show: []; topic: [id: string] }>()
</script>

<template>
  <div class="ss" data-test="skill-sheet">
    <div class="ss-crumb">Навичка</div>
    <h2>{{ skill.name }}</h2>
    <p v-if="skill.description">{{ skill.description }}</p>
    <SkillBars v-if="progress" :progress="progress" />
    <p v-else class="ss-off" data-test="skill-off">
      Поза ціллю: у вашому шляху цієї навички немає.
    </p>
    <button class="e-btn wide" type="button" data-test="skill-show" @click="emit('show')">
      Показати на шляху
    </button>
    <h3>{{ plural(topics.length, 'тема', 'теми', 'тем') }}</h3>
    <button
      v-for="t in topics"
      :key="t.id"
      class="sk-topic"
      type="button"
      data-test="skill-topic"
      @click="emit('topic', t.id)"
    >
      <i class="sk-dot" :class="{ known: t.known }" />
      <span>{{ t.name }}</span>
    </button>
  </div>
</template>

<style>
.ss-crumb {
  font-size: 13px;
  color: var(--e-ink-2);
  margin-top: 6px;
}
.ss h2 {
  font: 600 26px/1.2 var(--e-serif);
  letter-spacing: -0.01em;
  margin: 4px 0 10px;
  text-wrap: balance;
}
.ss .e-btn {
  margin-top: 18px;
}
.ss h3 {
  font-weight: 600;
  font-size: 15px;
  margin: 26px 0 6px;
}
.ss-off {
  color: var(--e-ink-2);
  font-size: 15px;
}
</style>

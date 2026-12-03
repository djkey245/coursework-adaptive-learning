<script setup lang="ts">
import type { SkillInfo, SkillProgress } from '@/api/types'
import Icon from '@/components/ui/Icon.vue'
import SkillBars from './SkillBars.vue'

export interface SkillTopic {
  id: string
  name: string
  known: boolean
}

defineProps<{
  skill: SkillInfo
  /** Запис `roadmap.skills`; `null` — навичка поза ціллю. */
  progress: SkillProgress | null
  topics: SkillTopic[]
  expanded: boolean
}>()
const emit = defineEmits<{ open: []; toggle: []; topic: [id: string] }>()
</script>

<template>
  <article class="sk-card" data-test="skill-card">
    <div class="sk-head">
      <button class="sk-main" type="button" data-test="skill-open" @click="emit('open')">
        <h2>{{ skill.name }}</h2>
        <p v-if="skill.description">{{ skill.description }}</p>
        <SkillBars v-if="progress" :progress="progress" />
        <span v-else class="sk-off" data-test="skill-off">Поза ціллю</span>
      </button>
      <button
        class="e-icon sk-tog"
        :class="{ open: expanded }"
        type="button"
        :aria-expanded="expanded"
        :aria-label="(expanded ? 'Згорнути теми: ' : 'Розгорнути теми: ') + skill.name"
        data-test="skill-toggle"
        @click="emit('toggle')"
      >
        <Icon name="chevron" />
      </button>
    </div>
    <div v-if="expanded" class="sk-topics" data-test="skill-topics">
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
  </article>
</template>

<style>
.sk-card {
  background: var(--e-card);
  border-radius: 18px;
  box-shadow: 0 0 0 1px var(--e-line);
  break-inside: avoid;
}
.sk-head {
  display: flex;
  align-items: flex-start;
}
.sk-main {
  flex: 1;
  min-width: 0;
  min-height: 44px;
  padding: 16px 4px 16px 18px;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  font: inherit;
}
.sk-main h2 {
  font: 600 19px/1.25 var(--e-serif);
  margin: 0 0 6px;
  text-wrap: balance;
}
.sk-main p {
  margin: 0 0 12px;
  color: var(--e-ink-2);
  font-size: 15px;
  line-height: 1.45;
}
.sk-off {
  display: inline-block;
  font-size: 13px;
  color: var(--e-ink-2);
  box-shadow: inset 0 0 0 1px var(--e-line-2);
  border-radius: 999px;
  padding: 3px 10px;
}
.sk-tog {
  margin: 8px 8px 0 0;
  flex: none;
}
.sk-tog .e-svg {
  transform: rotate(-90deg);
  transition: transform 0.2s var(--e-ease);
}
.sk-tog.open .e-svg {
  transform: none;
}
.sk-topics {
  border-top: 1px solid var(--e-line);
  padding: 4px 18px 8px;
}
.sk-topic {
  display: flex;
  align-items: center;
  gap: 12px;
  width: 100%;
  min-height: 44px;
  padding: 6px 0;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  font: 400 16px/1.35 var(--e-serif);
}
.sk-topic + .sk-topic {
  border-top: 1px solid var(--e-line);
}
.sk-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex: none;
  box-shadow: inset 0 0 0 2px var(--e-line-2);
}
.sk-dot.known {
  background: var(--e-acc);
  box-shadow: none;
}
</style>

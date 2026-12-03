<script setup lang="ts">
import { ref, watch, watchEffect } from 'vue'
import Icon from '@/components/ui/Icon.vue'
import { minutesText } from '@/lib/format'
import { plural } from '@/lib/plural'

export interface StageView {
  index: number
  title: string
  minutes: number
  ids: string[]
  /** Позначки тесту рівня: теми для повторення й слабкі місця. */
  marks?: { review: string[]; focus: string[]; known?: string[] }
}

const props = defineProps<{
  stages: StageView[]
  names: Map<string, string>
  known: Set<string>
  highlighted: Set<string>
  currentId: string | null
  /** Етап із наступною темою; `null` — усе відмічено. */
  currentStage?: number | null
  selectedId: string | null
}>()
const emit = defineEmits<{ open: [id: string]; 'know-stage': [ids: string[]] }>()

const opened = ref(new Set<number>())
let initial = true
// Поточний етап відкритий за замовчуванням; далі стан визначає учень.
watchEffect(() => {
  if (initial && props.stages.length) {
    opened.value = new Set([props.currentStage ?? props.stages[0].index])
    initial = false
  }
})

// Коли поточним стає інший етап (відмічено останню тему попереднього), він розгортається:
// наступна тема має бути видна у списку.
watch(
  () => props.currentStage,
  (cur, prev) => {
    if (cur == null || cur === prev || initial || opened.value.has(cur)) return
    opened.value = new Set([...opened.value, cur])
  },
)

function toggle(index: number) {
  const next = new Set(opened.value)
  if (!next.delete(index)) next.add(index)
  opened.value = next
}

function markOf(s: StageView, id: string): { text: string; kind: 'focus' | 'review' } | null {
  if (s.marks?.focus.includes(id)) return { text: 'слабке місце', kind: 'focus' }
  if (s.marks?.review.includes(id)) return { text: 'повторення', kind: 'review' }
  return null
}

function knownIn(s: StageView): number {
  return s.ids.filter((id) => props.known.has(id)).length
}

function done(s: StageView): boolean {
  return knownIn(s) === s.ids.length
}
</script>

<template>
  <section class="e-stages" data-test="stages">
    <h2>Етапи</h2>
    <div
      v-for="(s, i) in stages"
      :key="s.index"
      class="e-stage"
      :class="{ open: opened.has(s.index), cur: s.index === currentStage, done: done(s) }"
      data-test="stage"
    >
      <button
        class="e-sh"
        type="button"
        :aria-expanded="opened.has(s.index)"
        data-test="stage-head"
        @click="toggle(s.index)"
      >
        <span class="e-mark" data-test="stage-mark">
          <Icon v-if="done(s)" name="check" />
          <template v-else>{{ i + 1 }}</template>
        </span>
        <span>
          <b>{{ s.title }}</b>
          <small>
            {{ plural(s.ids.length, 'тема', 'теми', 'тем') }}
            <template v-if="done(s)"> · усе знайоме</template>
            <template v-else>
              , {{ minutesText(s.minutes)
              }}<template v-if="knownIn(s)">, знайомих {{ knownIn(s) }}</template>
            </template>
          </small>
        </span>
        <span class="e-chev"><Icon name="chevron" /></span>
      </button>
      <div v-if="opened.has(s.index)" class="e-body">
        <div class="e-list">
          <button
            v-for="id in s.ids"
            :key="id"
            class="e-t"
            :class="{
              known: known.has(id),
              cur: id === currentId,
              hl: highlighted.has(id),
              sel: id === selectedId,
            }"
            type="button"
            data-test="topic"
            @click="emit('open', id)"
          >
            <span class="n">{{ names.get(id) ?? id }}</span>
            <span v-if="known.has(id)" class="m"><Icon name="check" />Знаю</span>
            <span
              v-else-if="markOf(s, id)"
              class="e-tag"
              :class="markOf(s, id)!.kind"
              data-test="mark"
              >{{ markOf(s, id)!.text }}</span
            >
          </button>
        </div>
        <div v-if="!done(s)" class="e-foot">
          <button
            class="e-link"
            type="button"
            data-test="stage-know"
            @click="emit('know-stage', s.ids)"
          >
            Я знаю весь етап
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style>
.e-stages {
  margin-top: 36px;
}
.e-stages > h2 {
  font: 600 20px/1.3 var(--e-serif);
  margin: 0 0 6px;
}
.e-stage {
  position: relative;
}
.e-stage::before {
  content: '';
  position: absolute;
  left: 21px;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--e-line);
}
.e-stage:first-of-type::before {
  top: 36px;
}
.e-stage:last-child::before {
  bottom: auto;
  height: 36px;
}
.e-sh {
  position: relative;
  display: grid;
  grid-template-columns: 44px 1fr 44px;
  gap: 14px;
  align-items: center;
  width: 100%;
  min-height: 72px;
  padding: 12px 0;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
}
.e-mark {
  width: 44px;
  height: 44px;
  border-radius: 50%;
  display: grid;
  place-items: center;
  background: var(--e-paper);
  box-shadow: inset 0 0 0 2px var(--e-line-2);
  font-size: 15px;
  font-weight: 600;
  color: var(--e-ink-2);
  font-variant-numeric: tabular-nums;
}
.done > .e-sh .e-mark {
  background: var(--e-acc-soft);
  box-shadow: none;
  color: var(--e-acc-ink);
}
.cur > .e-sh .e-mark {
  background: var(--e-card);
  box-shadow: inset 0 0 0 2.5px var(--e-acc);
  color: var(--e-acc-ink);
}
.e-sh b {
  display: block;
  font-weight: 600;
  font-size: 17px;
  line-height: 1.3;
}
.e-sh small {
  display: block;
  color: var(--e-ink-2);
  font-size: 14px;
  margin-top: 2px;
  font-variant-numeric: tabular-nums;
}
.e-chev {
  justify-self: center;
  color: var(--e-ink-2);
  transition: transform 0.2s var(--e-ease);
}
.open > .e-sh .e-chev {
  transform: rotate(180deg);
}
.e-body {
  padding: 0 0 16px 58px;
}
.e-list {
  background: var(--e-card);
  border-radius: 16px;
  box-shadow: var(--e-shadow);
  overflow: hidden;
}
.e-t {
  display: grid;
  grid-template-columns: 1fr auto;
  gap: 12px;
  align-items: center;
  width: 100%;
  min-height: 60px;
  padding: 12px 18px;
  border: 0;
  background: none;
  color: inherit;
  text-align: left;
  position: relative;
}
/* Кути крайніх тем повторюють заокруглення списку, інакше рамка вибраної теми обрізається. */
.e-t:first-child {
  border-top-left-radius: 16px;
  border-top-right-radius: 16px;
}
.e-t:last-child {
  border-bottom-left-radius: 16px;
  border-bottom-right-radius: 16px;
}
.e-t + .e-t {
  border-top: 1px solid var(--e-line);
}
.e-t .n {
  font: 500 17px/1.35 var(--e-serif);
}
.e-t .m {
  font-size: 14px;
  color: var(--e-acc);
  display: flex;
  align-items: center;
  gap: 6px;
  white-space: nowrap;
}
/* Позначки тесту рівня — лейбли: слабке місце тепле, повторення — акцентне. */
.e-tag {
  font-size: 13px;
  font-weight: 500;
  line-height: 1;
  padding: 6px 10px;
  border-radius: 999px;
  white-space: nowrap;
}
.e-tag.focus {
  background: var(--e-hl);
  color: light-dark(#7a5a0c, var(--e-hl-bar));
}
.e-tag.review {
  background: var(--e-acc-soft);
  color: var(--e-acc-ink);
}
.e-t.known .n {
  color: var(--e-ink-2);
}
.e-t.cur {
  background: var(--e-acc-soft);
}
.e-t.cur::before,
.e-t.hl::before {
  content: '';
  position: absolute;
  left: 0;
  top: 10px;
  bottom: 10px;
  width: 4px;
  border-radius: 0 3px 3px 0;
  background: var(--e-acc);
}
.e-t.hl {
  background: var(--e-hl);
}
.e-t.hl::before {
  background: var(--e-hl-bar);
}
.e-t.sel {
  box-shadow: inset 0 0 0 2px var(--e-acc);
}
.e-t:active {
  background: var(--e-line);
}
.e-foot {
  display: flex;
  justify-content: flex-end;
  margin-top: 4px;
}
</style>

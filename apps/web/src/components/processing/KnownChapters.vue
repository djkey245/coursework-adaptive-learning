<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import { api } from '@/api/endpoints'
import type { BookChapter } from '@/api/types'

/**
 * Розділи книги, які учень уже знає: позначені випадають зі шляху, якщо тест рівня їх не
 * спростує (ADR-0026). Зміст береться із закладок чи дерева ще під час обробки книги.
 */
const props = defineProps<{ projectId: string; modelValue: string[] }>()
const emit = defineEmits<{ 'update:modelValue': [value: string[]] }>()

const POLL_MS = 3000
const MAX_POLLS = 20

const chapters = ref<BookChapter[] | null>(null)
const failed = ref(false)
let timer: ReturnType<typeof setTimeout> | null = null
let polls = 0

async function load() {
  try {
    const out = await api.plan.chapters(props.projectId)
    if (out.status === 'ok') {
      chapters.value = out.chapters
      return
    }
  } catch {
    failed.value = true
    return
  }
  // Зміст ще не готовий: пробуємо ще, доки учень на картці.
  if (++polls < MAX_POLLS) timer = setTimeout(load, POLL_MS)
  else failed.value = true
}

function toggle(anchor: string) {
  const set = new Set(props.modelValue)
  if (set.has(anchor)) set.delete(anchor)
  else set.add(anchor)
  emit('update:modelValue', [...set])
}

onMounted(load)
onBeforeUnmount(() => {
  if (timer) clearTimeout(timer)
})
</script>

<template>
  <div class="kc" data-test="known-chapters">
    <p v-if="chapters === null && !failed" class="kc-note" role="status">
      Читаю зміст книги… Можете трохи зачекати або пропустити цей крок.
    </p>
    <p v-else-if="failed || chapters?.length === 0" class="kc-note">
      Зміст книги поки недоступний — цей крок можна пропустити.
    </p>
    <ul v-else class="kc-list">
      <li v-for="ch in chapters" :key="ch.anchor">
        <button
          class="kc-opt"
          type="button"
          data-test="chapter"
          :aria-pressed="modelValue.includes(ch.anchor)"
          @click="toggle(ch.anchor)"
        >
          {{ ch.title }}
        </button>
      </li>
    </ul>
  </div>
</template>

<style>
.kc-note {
  margin: 0;
  color: var(--e-ink-2);
}
.kc-list {
  list-style: none;
  margin: -4px;
  padding: 4px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  max-height: 46vh;
  overflow-y: auto;
}
.kc-opt {
  width: 100%;
  min-height: 48px;
  padding: 10px 16px;
  border: 0;
  border-radius: 12px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  font-size: 16px;
  text-align: left;
}
.kc-opt[aria-pressed='true'] {
  box-shadow: 0 0 0 2px var(--e-acc);
  background: var(--e-acc-soft);
}
.kc-opt:focus-visible {
  outline: 2px solid var(--e-acc);
  outline-offset: 2px;
}
</style>

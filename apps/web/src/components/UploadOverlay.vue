<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ApiError } from '@/api/client'
import type { Project } from '@/api/types'
import { useLibrary } from '@/stores/library'
import Icon from './ui/Icon.vue'

const props = defineProps<{ profile?: 'default' | 'humanities' }>()
const emit = defineEmits<{ created: [project: Project]; close: [] }>()

const MAX_BYTES = 200 * 1024 * 1024
const EXT = /\.(pdf|epub)$/i

const library = useLibrary()
const input = ref<HTMLInputElement | null>(null)
const over = ref(false)
const sending = ref(false)
const sent = ref(0)
const error = ref('')
const fileName = ref('')

function check(file: File): string {
  // Вирішує розширення: браузери часто дають EPUB як `application/octet-stream` або порожній MIME.
  if (!EXT.test(file.name)) return 'Потрібен файл PDF або EPUB'
  if (file.size > MAX_BYTES) return 'Файл завеликий: максимум 200 МБ'
  return ''
}

async function send(file: File) {
  error.value = check(file)
  if (error.value) return
  fileName.value = file.name
  sending.value = true
  sent.value = 0
  try {
    const project = await library.upload(
      file,
      { profile: props.profile ?? 'auto' },
      (done, total) => (sent.value = total ? done / total : 0),
    )
    emit('created', project)
  } catch (e) {
    if (!(e instanceof ApiError)) throw e
    error.value = e.message
    sending.value = false
  }
}

function onPick(e: Event) {
  const file = (e.target as HTMLInputElement).files?.[0]
  if (file) void send(file)
  if (input.value) input.value.value = ''
}

function onDrop(e: DragEvent) {
  over.value = false
  const file = e.dataTransfer?.files?.[0]
  if (file) void send(file)
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape' && !sending.value) emit('close')
}
onMounted(() => document.addEventListener('keydown', onKey))
onUnmounted(() => document.removeEventListener('keydown', onKey))
</script>

<template>
  <section
    class="u open"
    role="dialog"
    aria-modal="true"
    aria-label="Нова книга"
    data-test="upload"
  >
    <div class="u-top">
      <b>Нова книга</b>
      <button
        class="e-icon"
        type="button"
        aria-label="Закрити"
        :disabled="sending"
        @click="emit('close')"
      >
        <Icon name="close" />
      </button>
    </div>
    <div class="u-body">
      <div class="u-pick">
        <h2>Завантажте книгу</h2>
        <p>Підручник у форматі PDF або EPUB з текстовим шаром, до 200 МБ.</p>

        <div v-if="sending" class="u-sending" role="status">
          <b>{{ fileName }}</b>
          <div class="e-track"><i :style="{ width: `${Math.round(sent * 100)}%` }" /></div>
          <small>{{
            sent >= 1
              ? 'Файл відправлено, чекаємо відповідь'
              : `Відправляю: ${Math.round(sent * 100)}%`
          }}</small>
        </div>
        <label
          v-else
          class="u-drop"
          :class="{ over }"
          @dragover.prevent="over = true"
          @dragleave="over = false"
          @drop.prevent="onDrop"
        >
          <Icon name="upload" />
          <b>Перетягніть файл сюди</b>
          <span>або натисніть, щоб вибрати</span>
          <input
            ref="input"
            type="file"
            accept=".pdf,.epub,application/pdf,application/epub+zip"
            hidden
            @change="onPick"
          />
        </label>

        <p v-if="error" class="u-err" role="alert">{{ error }}</p>
      </div>
    </div>
  </section>
</template>

<style>
.u {
  position: fixed;
  inset: 0;
  z-index: 20;
  background: var(--e-paper);
  display: flex;
  flex-direction: column;
}
.u-top {
  display: flex;
  align-items: center;
  gap: 8px;
  min-height: 64px;
  padding: 0 12px 0 24px;
  border-bottom: 1px solid var(--e-line);
}
.u-top b {
  flex: 1;
  font: 600 17px var(--e-serif);
}
.u-body {
  flex: 1;
  min-height: 0;
  overflow: auto;
}
.u-pick {
  max-width: 640px;
  margin: 0 auto;
  padding: 48px 24px;
}
.u-pick h2 {
  font: 600 32px/1.15 var(--e-serif);
  letter-spacing: -0.015em;
  margin: 0 0 8px;
}
.u-pick > p {
  color: var(--e-ink-2);
  margin: 0 0 28px;
}
.u-drop {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  padding: 48px 24px;
  border-radius: 22px;
  border: 2px dashed var(--e-line-2);
  background: var(--e-card);
  text-align: center;
  cursor: pointer;
  transition:
    border-color 0.15s,
    background 0.15s;
}
.u-drop.over {
  border-color: var(--e-acc);
  background: var(--e-acc-soft);
}
.u-drop .e-svg {
  width: 36px;
  height: 36px;
  color: var(--e-ink-2);
}
.u-drop span {
  color: var(--e-ink-2);
  font-size: 15px;
}
.u-sending {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 28px 24px;
  border-radius: 22px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
}
/* Назви файлів часто без пробілів (`Назва_книги_….pdf`): переносимо будь-де, а не за край картки. */
.u-sending b {
  overflow-wrap: anywhere;
}
.u-sending small {
  color: var(--e-ink-2);
  font-size: 14px;
  font-variant-numeric: tabular-nums;
}
.u-pick > .u-err {
  margin: 16px 0 0;
  padding: 12px 16px;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-err);
  color: var(--e-err);
  font-size: 15px;
}
</style>

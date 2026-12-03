<script setup lang="ts">
withDefaults(
  defineProps<{
    modelValue: string
    /** Режим чернетки (до `done`): без кнопки відправки. */
    draft?: boolean
    busy?: boolean
    error?: string
    /** Без власної кнопки й підказки: навігацію дає картка потоку. */
    bare?: boolean
  }>(),
  { draft: false, busy: false, error: '', bare: false },
)
const emit = defineEmits<{ 'update:modelValue': [value: string]; submit: [] }>()

const SUGGESTIONS = ['Уся книга', 'Основи', 'Підготовка до іспиту']
</script>

<template>
  <form class="gf" data-test="goal-form" @submit.prevent="emit('submit')">
    <label class="gf-label" for="goal-input">Чого ви хочете навчитись з цієї книги?</label>
    <textarea
      id="goal-input"
      class="gf-input"
      rows="3"
      maxlength="2000"
      placeholder="Наприклад: підготуватись до іспиту з розділів про функції"
      :value="modelValue"
      data-test="goal-input"
      @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
    />
    <div class="gf-sugg" role="group" aria-label="Підказки цілі">
      <button
        v-for="s in SUGGESTIONS"
        :key="s"
        class="gf-chip"
        type="button"
        data-test="suggestion"
        @click="emit('update:modelValue', s)"
      >
        {{ s }}
      </button>
    </div>
    <p v-if="error" class="gf-err" role="alert" data-test="goal-error">{{ error }}</p>
    <p v-if="draft && !bare" class="gf-hint">
      Збережемо ціль і надішлемо її, щойно книга буде готова. Назви розділів з’являться після
      обробки.
    </p>
    <button
      v-else-if="!bare"
      class="e-btn"
      type="submit"
      data-test="goal-submit"
      :disabled="busy || !modelValue.trim()"
    >
      {{ busy ? 'Складаю шлях…' : 'Скласти шлях' }}
    </button>
  </form>
</template>

<style>
.gf {
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.gf-label {
  font-weight: 600;
}
.gf-input {
  width: 100%;
  min-height: 96px;
  padding: 14px 16px;
  border: 0;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line-2);
  color: var(--e-ink);
  font: 16px/1.5 var(--e-sans);
  resize: vertical;
}
.gf-input:focus-visible {
  outline: 2px solid var(--e-acc);
  outline-offset: 2px;
}
.gf-sugg {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.gf-chip {
  min-height: 44px;
  padding: 0 16px;
  border: 0;
  border-radius: 999px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  font-size: 15px;
}
.gf-err {
  margin: 0;
  color: var(--e-err);
  font-size: 15px;
}
.gf-hint {
  margin: 0;
  font-size: 13px;
  color: var(--e-ink-2);
}
.gf .e-btn[disabled] {
  opacity: 0.35;
}
</style>

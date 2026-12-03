<script setup lang="ts">
import { ref, watch } from 'vue'
import type { Plan, Purpose } from '@/api/types'
import GoalForm from '@/components/GoalForm.vue'
import { getGoalDraft, setGoalDraft } from '@/lib/drafts'

const props = defineProps<{
  projectId: string
  plan: Plan | null
  saving?: boolean
  error?: string
  /** `prefs` — зі шторки проєкту: без заголовка обробки й без чернетки цілі. */
  mode?: 'processing' | 'prefs'
  /** Частина картки потоку: `purpose` — під ціллю, `pace` — години й термін; без заголовка обробки. */
  step?: 'purpose' | 'pace'
}>()
const emit = defineEmits<{
  save: [patch: { purpose: Purpose | null; hours_per_week: number; deadline: string | null }]
}>()

const PURPOSES: { value: Purpose; label: string }[] = [
  { value: 'exam', label: 'Іспит' },
  { value: 'work', label: 'Робота' },
  { value: 'interest', label: 'Інтерес' },
  { value: 'other', label: 'Інше' },
]
const HOURS = [2, 5, 10, 15]

const purpose = ref<Purpose | null>(props.plan?.purpose ?? null)
const hours = ref<number>(props.plan?.hours_per_week ?? 5)
const deadline = ref<string>(props.plan?.deadline ?? '')
const goal = ref(props.mode === 'prefs' ? '' : (getGoalDraft(props.projectId) ?? ''))
const custom = ref(HOURS.includes(hours.value) ? '' : String(hours.value))

// План приходить із запізненням (GET /plan): підставляємо значення, поки учень нічого не змінив.
let touched = false
watch(
  () => props.plan,
  (plan) => {
    if (!plan || touched) return
    purpose.value = plan.purpose
    hours.value = plan.hours_per_week ?? 5
    deadline.value = plan.deadline ?? ''
    custom.value = HOURS.includes(hours.value) ? '' : String(hours.value)
  },
)

function save() {
  touched = true
  emit('save', {
    purpose: purpose.value,
    hours_per_week: hours.value,
    deadline: deadline.value || null,
  })
}

function pickPurpose(value: Purpose) {
  purpose.value = purpose.value === value ? null : value
  save()
}

function pickHours(n: number) {
  hours.value = n
  custom.value = ''
  save()
}

function commitCustom() {
  const n = Number(custom.value)
  if (!Number.isFinite(n) || n <= 0 || n > 168) {
    custom.value = HOURS.includes(hours.value) ? '' : String(hours.value)
    return
  }
  hours.value = n
  save()
}

function onGoal(value: string) {
  goal.value = value
  setGoalDraft(props.projectId, value)
}

/** Сьогодні за місцевим часом: `toISOString` дав би дату за UTC (уночі — вчорашню). */
function localToday(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`
}
const today = localToday()
</script>

<template>
  <section class="bq" data-test="base-questions" :aria-labelledby="step ? undefined : 'bq-title'">
    <h2 v-if="!step" id="bq-title">
      {{ mode === 'prefs' ? 'Темп і термін' : 'Поки книга обробляється' }}
    </h2>
    <p v-if="mode !== 'prefs' && !step" class="bq-sub">
      Кілька коротких питань допоможуть скласти ваш шлях.
    </p>

    <fieldset v-if="!step || step === 'purpose'" class="bq-field">
      <legend>Навіщо вам ця книга?</legend>
      <div class="bq-opts">
        <button
          v-for="p in PURPOSES"
          :key="p.value"
          class="bq-opt"
          type="button"
          data-test="purpose"
          :aria-pressed="purpose === p.value"
          @click="pickPurpose(p.value)"
        >
          {{ p.label }}
        </button>
      </div>
    </fieldset>

    <fieldset v-if="!step || step === 'pace'" class="bq-field">
      <legend>Скільки годин на тиждень?</legend>
      <div class="bq-opts">
        <button
          v-for="n in HOURS"
          :key="n"
          class="bq-opt"
          type="button"
          data-test="hours"
          :aria-pressed="hours === n && !custom"
          @click="pickHours(n)"
        >
          {{ n }}
        </button>
        <label class="bq-custom">
          <span class="bq-vh">Свій варіант, годин на тиждень</span>
          <input
            v-model="custom"
            type="number"
            inputmode="decimal"
            min="1"
            max="168"
            placeholder="Інше"
            data-test="hours-custom"
            @change="commitCustom"
            @keydown.enter.prevent="commitCustom"
          />
        </label>
      </div>
    </fieldset>

    <div v-if="!step || step === 'pace'" class="bq-field">
      <label for="bq-deadline" class="bq-legend">Є термін? <small>Необов’язково</small></label>
      <input
        id="bq-deadline"
        v-model="deadline"
        class="bq-date"
        type="date"
        :min="today"
        data-test="deadline"
        @change="save"
      />
    </div>

    <p v-if="error" class="bq-err" role="alert">{{ error }}</p>
    <p v-else-if="saving" class="bq-status" role="status">Зберігаю…</p>

    <GoalForm
      v-if="mode !== 'prefs' && !step"
      :model-value="goal"
      draft
      @update:model-value="onGoal"
    />
  </section>
</template>

<style>
.bq {
  max-width: 640px;
  width: 100%;
  margin: 0 auto;
  padding: 40px 32px 48px;
  display: flex;
  flex-direction: column;
  gap: 22px;
}
.bq h2 {
  font: 600 28px/1.2 var(--e-serif);
  letter-spacing: -0.01em;
  margin: 0;
}
.bq-sub {
  margin: -14px 0 0;
  color: var(--e-ink-2);
}
.bq-field {
  border: 0;
  margin: 0;
  padding: 0;
  min-width: 0;
}
.bq-field legend,
.bq-legend {
  padding: 0;
  margin-bottom: 14px;
  font-weight: 600;
  display: block;
}
.bq-legend small {
  font-weight: 400;
  color: var(--e-ink-2);
}
.bq-opts {
  display: flex;
  flex-wrap: wrap;
  gap: 12px;
}
.bq-opt {
  min-width: 56px;
  min-height: 48px;
  padding: 0 18px;
  border: 0;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  font-size: 16px;
}
.bq-opt[aria-pressed='true'] {
  box-shadow: 0 0 0 2px var(--e-acc);
  background: var(--e-acc-soft);
}
.bq-custom input,
.bq-date {
  min-height: 48px;
  padding: 0 14px;
  border: 0;
  border-radius: 14px;
  background: var(--e-card);
  box-shadow: 0 0 0 1px var(--e-line);
  color: var(--e-ink);
  font: 16px var(--e-sans);
}
.bq-custom input {
  width: 96px;
}
.bq-custom input:focus-visible,
.bq-date:focus-visible,
.bq-opt:focus-visible {
  outline: 2px solid var(--e-acc);
  outline-offset: 2px;
}
.bq-vh {
  position: absolute;
  width: 1px;
  height: 1px;
  overflow: hidden;
  clip-path: inset(50%);
}
.bq-err {
  margin: 0;
  color: var(--e-err);
  font-size: 15px;
}
.bq-status {
  margin: 0;
  color: var(--e-ink-2);
  font-size: 14px;
}
</style>

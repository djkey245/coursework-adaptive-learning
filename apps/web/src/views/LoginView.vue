<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import CodeInput from '../components/CodeInput.vue'
import { safeNext } from '../lib/safeNext'
import { useAuth } from '../stores/auth'

const RESEND_SECONDS = 60

const auth = useAuth()
const route = useRoute()
const router = useRouter()

const step = ref<'email' | 'code'>('email')
const email = ref('')
const error = ref('')
const busy = ref(false)
const cooldown = ref(0)
const codeInput = ref<InstanceType<typeof CodeInput> | null>(null)
const emailField = ref<HTMLInputElement | null>(null)

let timer: ReturnType<typeof setInterval> | undefined

function startCooldown(seconds: number) {
  cooldown.value = seconds
  clearInterval(timer)
  timer = setInterval(() => {
    cooldown.value -= 1
    if (cooldown.value <= 0) clearInterval(timer)
  }, 1000)
}
onBeforeUnmount(() => clearInterval(timer))

const canResend = computed(() => cooldown.value <= 0 && !busy.value)

async function sendCode(): Promise<boolean> {
  busy.value = true
  error.value = ''
  const res = await auth.requestCode(email.value.trim())
  busy.value = false
  if (res.ok) {
    startCooldown(RESEND_SECONDS)
    return true
  }
  error.value = res.retryAfter
    ? `${res.message.replace(/\.$/, '')}. Спробуйте за ${res.retryAfter} с`
    : res.message
  if (res.retryAfter) startCooldown(res.retryAfter)
  return false
}

async function submitEmail() {
  if (!email.value.trim() || busy.value || cooldown.value > 0) return
  if (await sendCode()) {
    step.value = 'code'
    await nextTick()
    codeInput.value?.focus()
  }
}

async function resend() {
  if (!canResend.value) return
  if (await sendCode()) codeInput.value?.reset()
}

async function submitCode(code: string) {
  if (busy.value) return
  busy.value = true
  error.value = ''
  const res = await auth.verify(email.value.trim(), code)
  busy.value = false
  if (res.ok) {
    await router.replace(safeNext(route.query.next))
    return
  }
  error.value = res.message
  codeInput.value?.reset()
}

function changeEmail() {
  step.value = 'email'
  error.value = ''
  nextTick(() => emailField.value?.focus())
}
</script>

<template>
  <main class="login" data-test="login">
    <section class="card">
      <h1>Adaptive Learning</h1>

      <form v-if="step === 'email'" novalidate @submit.prevent="submitEmail">
        <p class="lead">Введіть пошту — надішлемо код для входу.</p>
        <label class="label" for="email">Електронна пошта</label>
        <input
          id="email"
          ref="emailField"
          v-model="email"
          class="field"
          :class="{ bad: error }"
          type="email"
          inputmode="email"
          autocomplete="email"
          placeholder="you@example.com"
          :aria-invalid="!!error || undefined"
          :aria-describedby="error ? 'login-error' : undefined"
          autofocus
        />
        <p v-if="error" id="login-error" class="error" role="alert">{{ error }}</p>
        <button class="e-btn wide" type="submit" :disabled="busy || cooldown > 0 || !email.trim()">
          {{
            busy ? 'Надсилаємо…' : cooldown > 0 ? `Отримати код (${cooldown} с)` : 'Отримати код'
          }}
        </button>
      </form>

      <div v-else>
        <p class="lead">
          Ми надіслали шестизначний код на <strong>{{ email }}</strong>.
        </p>
        <CodeInput ref="codeInput" :disabled="busy" :invalid="!!error" @complete="submitCode" />
        <p v-if="error" class="error center" role="alert">{{ error }}</p>
        <div class="row">
          <button class="e-link" type="button" :disabled="!canResend" @click="resend">
            {{ cooldown > 0 ? `Надіслати ще раз (${cooldown} с)` : 'Надіслати ще раз' }}
          </button>
          <button class="e-link" type="button" @click="changeEmail">Інша пошта</button>
        </div>
      </div>
    </section>
  </main>
</template>

<style scoped>
.login {
  flex: 1;
  display: grid;
  place-items: center;
  padding: 24px;
  overflow: auto;
}
.card {
  width: min(440px, 100%);
  padding: 36px 32px;
  border: 1px solid var(--e-line);
  border-radius: 20px;
  background: var(--e-card);
  box-shadow: var(--e-shadow);
}
h1 {
  margin: 0 0 8px;
  font: 600 26px/1.2 var(--e-serif);
  text-align: center;
}
.lead {
  margin: 0 0 24px;
  color: var(--e-ink-2);
  text-align: center;
}
.lead strong {
  color: var(--e-ink);
  word-break: break-all;
}
.label {
  display: block;
  margin-bottom: 6px;
  font-size: 14px;
  font-weight: 500;
  color: var(--e-ink-2);
}
.field {
  width: 100%;
  min-height: 52px;
  padding: 0 16px;
  border: 1.5px solid var(--e-line-2);
  border-radius: 12px;
  background: var(--e-paper);
  color: var(--e-ink);
  font: inherit;
}
.field:focus {
  outline: none;
  border-color: var(--e-acc);
  box-shadow: 0 0 0 3px var(--e-acc-soft);
}
.field.bad {
  border-color: var(--e-err);
}
.error {
  margin: 8px 0 0;
  color: var(--e-err);
  font-size: 14px;
}
.center {
  text-align: center;
}
form .e-btn {
  margin-top: 20px;
}
.e-btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.row {
  display: flex;
  justify-content: space-between;
  margin-top: 20px;
}
.e-link:disabled {
  opacity: 0.5;
  cursor: default;
}
</style>

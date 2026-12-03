import { defineStore } from 'pinia'
import { ref } from 'vue'
import { api } from '../api/endpoints'
import { ApiError } from '../api/client'
import type { User } from '../api/types'

const MESSAGE_DEVICE_NAME =
  'Сесія не відкрилась: адреса застосунку не входить до SANCTUM_STATEFUL_DOMAINS. Перевірте налаштування сервера.'

export type AuthResult = { ok: true } | { ok: false; message: string; retryAfter?: number }

function toFailure(e: unknown): AuthResult {
  if (!(e instanceof ApiError)) throw e
  if (e.code === 'device_name_required') return { ok: false, message: MESSAGE_DEVICE_NAME }
  const retry = e.details.retry_after
  if (e.status === 429 && typeof retry === 'number') {
    return { ok: false, message: e.message, retryAfter: retry }
  }
  return { ok: false, message: e.message }
}

export const useAuth = defineStore('auth', () => {
  const user = ref<User | null>(null)
  const ready = ref(false)

  /** Стартова перевірка сесії: GET /me; 401 або збій мережі дають гостя. */
  async function init(): Promise<void> {
    try {
      user.value = await api.auth.me()
    } catch {
      user.value = null
    }
    ready.value = true
  }

  async function requestCode(email: string): Promise<AuthResult> {
    try {
      await api.auth.code(email)
      return { ok: true }
    } catch (e) {
      return toFailure(e)
    }
  }

  async function verify(email: string, code: string): Promise<AuthResult> {
    try {
      user.value = (await api.auth.verify(email, code)).user
      return { ok: true }
    } catch (e) {
      return toFailure(e)
    }
  }

  async function logout(): Promise<void> {
    try {
      await api.auth.logout()
    } finally {
      user.value = null
    }
  }

  return { user, ready, init, requestCode, verify, logout }
})

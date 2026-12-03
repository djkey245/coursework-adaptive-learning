/** Laravel Echo поверх Reverb: приватні канали проєктів з авторизацією через сесію й CSRF. */
import Echo from 'laravel-echo'
import Pusher from 'pusher-js'
import { csrfHeaders } from '@/api/client'
import type { QuizView, RunProgress } from '@/api/types'
import { reverbKey } from './config'

const AUTH_ENDPOINT = '/broadcasting/auth'

let instance: Echo<'reverb'> | null = null

type AuthCallback = (
  error: Error | null,
  data: { auth: string; channel_data?: string } | null,
) => void

/** Авторизатор каналів: `fetch` із cookie-сесією й тим самим XSRF-токеном, що й API-клієнт. */
function authorizer(channel: { name: string }) {
  return {
    authorize(socketId: string, callback: AuthCallback) {
      void (async () => {
        try {
          const headers = { ...(await csrfHeaders()), 'Content-Type': 'application/json' }
          const res = await fetch(AUTH_ENDPOINT, {
            method: 'POST',
            credentials: 'same-origin',
            headers,
            body: JSON.stringify({ socket_id: socketId, channel_name: channel.name }),
          })
          if (!res.ok) throw new Error(`Авторизація каналу: HTTP ${res.status}`)
          callback(null, await res.json())
        } catch (e) {
          callback(e instanceof Error ? e : new Error(String(e)), null)
        }
      })()
    },
  }
}

export function echo(): Echo<'reverb'> {
  if (instance) return instance
  const https = location.protocol === 'https:'
  const port = Number(location.port) || (https ? 443 : 80)
  Object.assign(window, { Pusher })
  instance = new Echo({
    broadcaster: 'reverb',
    key: reverbKey(),
    wsHost: location.hostname,
    wsPort: port,
    wssPort: port,
    forceTLS: https,
    enabledTransports: ['ws', 'wss'],
    authEndpoint: AUTH_ENDPOINT,
    authorizer,
  })
  return instance
}

/**
 * Викликає `cb` при відновленні з'єднання після розриву (перше підключення не рахується):
 * тоді SPA перечитує проєкт, бо події за час розриву могли бути втрачені.
 */
export function onReconnect(cb: () => void): () => void {
  const connection = echo().connector.pusher.connection
  let wasDisconnected = false
  const handler = ({ previous, current }: { previous: string; current: string }) => {
    if (current === 'connected') {
      if (wasDisconnected) cb()
      wasDisconnected = false
    } else if (previous === 'connected') {
      // Розрив: connected → connecting (типовий), unavailable, disconnected, failed.
      wasDisconnected = true
    }
  }
  connection.bind('state_change', handler)
  return () => connection.unbind('state_change', handler)
}

/** Кількість активних підписників на канал: `leave` лише коли відписався останній. */
const subscribers = new Map<string, number>()

/** Підписка на `projects.{id}`; кілька підписників (бібліотека, сторінка проєкту) не заважають одне одному. */
export function subscribeProject(id: string, onProgress: (p: RunProgress) => void): () => void {
  const name = `projects.${id}`
  const channel = echo().private(name)
  channel.listen('.progress', onProgress)
  subscribers.set(name, (subscribers.get(name) ?? 0) + 1)
  let active = true
  return () => {
    if (!active) return
    active = false
    channel.stopListening('.progress', onProgress)
    const left = (subscribers.get(name) ?? 1) - 1
    if (left > 0) {
      subscribers.set(name, left)
    } else {
      subscribers.delete(name)
      echo().leave(name)
    }
  }
}

/** Підписка на `.quiz` того ж каналу: стан тесту рівня (публічний вигляд) після кожної зміни. */
export function subscribeQuiz(id: string, onQuiz: (q: QuizView) => void): () => void {
  const name = `projects.${id}`
  const channel = echo().private(name)
  channel.listen('.quiz', onQuiz)
  subscribers.set(name, (subscribers.get(name) ?? 0) + 1)
  let active = true
  return () => {
    if (!active) return
    active = false
    channel.stopListening('.quiz', onQuiz)
    const left = (subscribers.get(name) ?? 1) - 1
    if (left > 0) {
      subscribers.set(name, left)
    } else {
      subscribers.delete(name)
      echo().leave(name)
    }
  }
}

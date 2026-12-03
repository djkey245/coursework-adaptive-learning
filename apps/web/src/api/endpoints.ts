/** Типізовані виклики Laravel API v1 (шлях і метод звірено з apps/api/routes/api.php). */
import { request, requestBytes, upload } from './client'
import type {
  BookPages,
  ChaptersOut,
  Graph,
  Overrides,
  Plan,
  PlanPatch,
  Project,
  QuizAnswerOut,
  QuizView,
  Report,
  Roadmap,
  SkillInfo,
  SphereCard,
  TopicCheck,
  TopicCheckAnswer,
  UploadProfile,
  User,
} from './types'

const p = (id: string) => `/projects/${id}`

export const api = {
  auth: {
    /** Завжди 202 з порожнім об'єктом. */
    code: (email: string) => request<Record<string, never>>('POST', '/auth/code', { email }),
    /** Без `device_name`: Laravel відкриває cookie-сесію. */
    verify: (email: string, code: string) =>
      request<{ user: User }>('POST', '/auth/verify', { email, code }),
    logout: () => request<void>('POST', '/auth/logout'),
    me: () => request<User>('GET', '/me'),
  },

  projects: {
    list: async () => (await request<{ data: Project[] }>('GET', '/projects')).data,
    get: (id: string) => request<Project>('GET', p(id)),
    create(
      file: File,
      opts: { title?: string; profile?: UploadProfile },
      onProgress: (sent: number, total: number) => void,
    ) {
      const form = new FormData()
      form.append('file', file)
      if (opts.title) form.append('title', opts.title)
      if (opts.profile) form.append('profile', opts.profile)
      return upload<Project>('/projects', form, onProgress)
    },
    rename: (id: string, title: string) => request<Project>('PATCH', p(id), { title }),
    remove: (id: string) => request<void>('DELETE', p(id)),
    retry: (id: string) => request<Project>('POST', `${p(id)}/retry`),
    /** Наразі Laravel відповідає 409 `reupload_required`. */
    reprocess: (id: string, profile: UploadProfile) =>
      request<Project>('POST', `${p(id)}/reprocess`, { profile }),
  },

  book: {
    graph: (id: string) => request<Graph>('GET', `${p(id)}/graph`),
    report: (id: string) => request<Report>('GET', `${p(id)}/report`),
    skills: (id: string) => request<SkillInfo[]>('GET', `${p(id)}/skills`),
    sphere: (id: string, sphereId: string) =>
      request<SphereCard>('GET', `${p(id)}/spheres/${sphereId}`),
    /** Текст сторінок `[start; end]` (EPUB або запасний режим читалки). */
    pages: (id: string, start: number, end: number) =>
      request<BookPages>('GET', `${p(id)}/pages?start=${start}&end=${end}`),
    /** Сторінки оригінального PDF окремим документом. */
    pagesPdf: (id: string, start: number, end: number) =>
      requestBytes(`${p(id)}/pages.pdf?start=${start}&end=${end}`),
  },

  check: {
    start: (id: string, sphereId: string) =>
      request<TopicCheck>('POST', `${p(id)}/spheres/${sphereId}/check`),
    answer: (id: string, checkId: string, itemId: string, choice: number) =>
      request<TopicCheckAnswer>('POST', `${p(id)}/checks/${checkId}/answer`, {
        item_id: itemId,
        choice_index: choice,
      }),
  },

  plan: {
    get: (id: string) => request<Plan>('GET', `${p(id)}/plan`),
    put: (id: string, patch: PlanPatch) => request<Plan>('PUT', `${p(id)}/plan`, patch),
    known: (id: string, sphereIds: string[], known: boolean) =>
      request<{ overrides: Overrides }>('POST', `${p(id)}/known`, { sphere_ids: sphereIds, known }),
    roadmap: (id: string) => request<Roadmap>('GET', `${p(id)}/roadmap`),
    /** Розділи зі змісту книги: доступні ще під час обробки. */
    chapters: (id: string) => request<ChaptersOut>('GET', `${p(id)}/chapters`),
  },
  quiz: {
    get: (id: string) => request<QuizView>('GET', `${p(id)}/quiz`),
    answer: (id: string, itemId: string, choice: number) =>
      request<QuizAnswerOut>('POST', `${p(id)}/quiz/answer`, {
        item_id: itemId,
        choice_index: choice,
      }),
    more: (id: string) => request<QuizView>('POST', `${p(id)}/quiz/more`),
    finish: (id: string) => request<QuizView>('POST', `${p(id)}/quiz/finish`),
  },
}

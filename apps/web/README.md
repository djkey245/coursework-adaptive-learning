# apps/web — Vue SPA

Клієнт системи самонавчання: Vue 3 (`<script setup>`), TypeScript, Vite, Vue Router, Pinia.
Інтерфейс орієнтований на планшет (≈768–1366 px), дизайн E; токени — `src/styles/tokens.css`.
Дані — лише з Laravel API (`/api`), у dev запити проксуються на `localhost:8000`.

## Скрипти

- `npm run dev` — dev-сервер Vite (порт 5173)
- `npm run build` — перевірка типів і збірка в `dist/`
- `npm run test` — Vitest (jsdom)
- `npm run lint` — ESLint (flat config) ; `npm run format` — Prettier
- `npm run typecheck` — `vue-tsc --noEmit`

## Контейнер

`Dockerfile` збирає SPA (`node:22-alpine`) і віддає її через `nginx:1.27-alpine`; той самий
nginx проксує `/api`, `/sanctum`, `/broadcasting` на Laravel і `/app` на Reverb (один origin).
`docker/entrypoint.sh` пише `config.js` із `REVERB_APP_KEY` при старті. Деталі: ADR-0018 і
`docs/deploy.md`.

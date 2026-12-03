# Розгортання в Docker

Увесь стек описано в одному `docker-compose.yml` у корені репозиторію, і кожен сервіс
працює в окремому контейнері ([ADR-0017](decisions/0017-rozghortannia-v-docker-compose.md)).

| Контейнер | Образ | Що робить | Порт назовні |
|---|---|---|---|
| `postgres` | `pgvector/pgvector:pg17` | БД `al`: схеми `knowledge` (Python) і `app` (Laravel) | `127.0.0.1:5433` |
| `mailpit` | `axllent/mailpit` | SMTP для локальної перевірки листів із кодом входу | `127.0.0.1:1025`, UI `127.0.0.1:8025` |
| `knowledge-migrate` | `adaptive-learning/knowledge` | `alembic upgrade head`, разовий | — |
| `knowledge` | `adaptive-learning/knowledge` | Python API (`al serve`), лише для Laravel | `127.0.0.1:8100` |
| `knowledge-worker` | `adaptive-learning/knowledge` | обробка книг із черги (`al worker`) | — |
| `api-migrate` | `adaptive-learning/api` | `php artisan migrate --force`, разовий | — |
| `api` | `adaptive-learning/api` | Laravel API на FrankenPHP | `APP_PORT` (8000) |
| `queue` | `adaptive-learning/api` | `queue:work`: трансляція прогресу в Reverb | — |
| `reverb` | `adaptive-learning/api` | WebSocket-сервер для SPA | `REVERB_PUBLIC_PORT` (8080) |
| `web` | `adaptive-learning/web` (`nginx:1.27-alpine`) | SPA і проксі `/api`, `/sanctum`, `/broadcasting` → `api`, `/app` → `reverb`; один origin ([ADR-0018](decisions/0018-spa-v-konteineri-nginx-odyn-origin.md)) | `WEB_PORT` (8088) |

Порядок запуску задано через `depends_on`. Спершу стартує Postgres, далі міграції Python і
Laravel, а вже потім застосунки. Завантажені книги лежать у томі `books`, а БД — у томі
`pgdata`.

## Перший запуск

```bash
cp .env.example .env
# заповнити секрети (нижче) і за потреби GEMINI_API_KEY
docker compose up -d --build
docker compose ps
curl http://localhost:8088/api/v1/health   # {"app":true,"db":true,"knowledge":true}
```

Далі відкрийте `http://localhost:8088` (контейнер `web`), введіть пошту й візьміть код входу з
Mailpit: `http://localhost:8025`. API напряму доступний і на `http://localhost:8000`, але
браузеру потрібен лише `web`: SPA, API і WebSocket працюють в одному origin, без CORS.

Ключ Reverb не вшивається в збірку SPA: `web` при старті пише `config.js` зі змінної
`REVERB_APP_KEY`, тож після зміни ключа достатньо `docker compose up -d web`.

`SANCTUM_STATEFUL_DOMAINS` за замовчуванням уже містить `localhost:${WEB_PORT}` і
`127.0.0.1:${WEB_PORT}`. Якщо ви задаєте цю змінну в `.env` явно, додайте в неї домен і порт
`web` (наприклад, після зміни `WEB_PORT`), інакше вхід не працюватиме.

### Секрети

Згенеруйте значення один раз і впишіть їх у `.env`. Файл `.env` у git не потрапляє.

```bash
echo "APP_KEY=base64:$(openssl rand -base64 32)"
echo "AL_SERVICE_TOKEN=$(openssl rand -hex 24)"
echo "AL_WEBHOOK_SECRET=$(openssl rand -hex 24)"
echo "REVERB_APP_ID=$(shuf -i 100000-999999 -n 1)"
echo "REVERB_APP_KEY=$(openssl rand -hex 10)"
echo "REVERB_APP_SECRET=$(openssl rand -hex 16)"
echo "POSTGRES_PASSWORD=$(openssl rand -hex 12)"
echo "AL_KNOWLEDGE_DB_PASSWORD=$(openssl rand -hex 12)"
echo "AL_APP_DB_PASSWORD=$(openssl rand -hex 12)"
```

Без цих змінних контейнери Laravel не стартують і пишуть у лог, якої змінної бракує. Паролі
ролей БД застосовуються лише тоді, коли том `pgdata` створюється вперше. Щоб змінити їх
пізніше, виконайте `ALTER ROLE … PASSWORD` у `psql` і оновіть `.env`.

## Перевірка без витрат

Якщо в `.env` задати `AL_DRY_RUN=1`, Python-сервіс і воркер працюватимуть із фейковими
LLM-клієнтами. Книга тоді проходить усі кроки до `done`, а платних викликів немає: у
`knowledge.llm_calls` будуть лише моделі `dry-run:*` із `cost_usd = 0`. Для справжньої обробки
поставте `AL_DRY_RUN=0` і задайте `GEMINI_API_KEY`.

Наскрізну перевірку в Docker (код входу з Mailpit, завантаження PDF, `done`, план, роадмап,
воронка) описано в
[експерименті 16](../research/experiments/16-laravel-naskrizno-dry-run/README.md).

## На сервері

1. Встановіть Docker Engine і плагін Compose, склонуйте репозиторій і заповніть `.env`:
   - `APP_URL=https://<домен>`;
   - `SESSION_SECURE_COOKIE=true`;
   - `SANCTUM_STATEFUL_DOMAINS=<домен>` (адреса, з якої користувач відкриває `web`);
   - `SESSION_DOMAIN=.<домен>`;
   - `MAIL_*` справжнього SMTP-сервера.
2. `docker compose up -d --build`.
3. Поставте перед стеком зворотний проксі з TLS (Caddy, nginx або Traefik):
   - увесь `https://<домен>` (включно з WebSocket) → `127.0.0.1:${WEB_PORT}`: контейнер `web`
     сам розводить `/api`, `/sanctum`, `/broadcasting` на Laravel, а `/app` на Reverb. Проксі
     має передавати `Host` і `Upgrade`/`Connection` для WebSocket.

   Щоб `web` та порти `api` і `reverb` не були доступні ззовні напряму, прив'яжіть їх до
   `127.0.0.1` у `docker-compose.override.yml`.
4. Mailpit на сервері не потрібен. Якщо `MAIL_HOST` вказує на справжній SMTP, контейнер
   `mailpit` можна не запускати: `docker compose up -d --scale mailpit=0`.

Оновлення: `git pull && docker compose up -d --build`. Міграції виконаються автоматично в
`knowledge-migrate` і `api-migrate` до старту застосунків.

Резервна копія БД:

```bash
docker compose exec postgres pg_dump -U postgres -Fc al > al-$(date +%F).dump
```

## Локальна розробка без контейнерів застосунку

Для інтерфейсу достатньо `npm run dev` у `apps/web` (Vite, порт 5173): він проксує запити на
`localhost:8000` і `localhost:8080`, а ключ Reverb береться з `.env.local`
(`VITE_REVERB_APP_KEY`).

Як і раніше, Python-сервіс і Laravel можна запускати з хоста. З Docker тоді потрібні лише БД і
пошта:

```bash
docker compose up -d postgres mailpit
```

Далі див. `services/knowledge/README.md` і `apps/api/README.md`. Тести використовують БД
`al_test` у тому ж Postgres.

Якщо Postgres уже працював зі старою конфігурацією (`init.sql`), `docker compose up` один раз
перестворить його контейнер. Дані в томі `pgdata` при цьому зберігаються, а скрипти
ініціалізації повторно не виконуються.

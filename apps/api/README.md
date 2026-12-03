# Adaptive Learning — Laravel API

Продуктовий бекенд над Python knowledge-сервісом (Laravel 12, лише API, без Inertia). Пише тільки в схему `app` (роль `al_app`), у схему `knowledge` не лізе — до неї ходить Python.

## Запуск

```bash
cd apps/api
composer install
cp .env.example .env && php artisan key:generate   # заповнити DB_PASSWORD, AL_SERVICE_TOKEN, AL_WEBHOOK_SECRET
docker compose up -d postgres mailpit              # з кореня репозиторію

php artisan serve --port 8000     # HTTP API
php artisan queue:work            # черга (QUEUE_CONNECTION=database)
php artisan reverb:start          # WebSocket
```

Увесь стек у контейнерах (зокрема цей API, чергу й Reverb) — див. [docs/deploy.md](../../docs/deploy.md).

Перевірка: `GET http://localhost:8000/api/v1/health` → `{"app": true, "db": true, "knowledge": true}`.

Тести (Pest, БД `al_test`, схема `app`): `php artisan test`; стиль: `./vendor/bin/pint --test`.

## Змінні оточення

| Змінна | Призначення |
| :--- | :--- |
| `DB_*`, `DB_SEARCH_PATH=app` | Postgres (хост-порт `5433`, БД `al`, роль `al_app`). |
| `AL_KNOWLEDGE_URL` | Адреса Python-сервісу (типово `http://127.0.0.1:8100`). |
| `AL_SERVICE_TOKEN` | Bearer-токен Laravel → Python; той самий, що в Python. |
| `AL_WEBHOOK_SECRET` | Секрет підпису вебхука Python → Laravel. |
| `MAIL_*` | SMTP; локально — Mailpit (`127.0.0.1:1025`). |
| `REVERB_*` | Ключі WebSocket-сервера. |

Секрети лише в `.env` (не в git); у `.env.example` — порожні значення.

## Mailpit

Локальна пошта: SMTP `localhost:1025`, веб-інтерфейс <http://localhost:8025>.

## Формат помилок

Усі помилки API: `{"code": str, "message": str, "details": object}` — `validation_error` (422), `unauthorized` (401), `not_found` (404), коди й статуси Python (`KnowledgeException`), `knowledge_unavailable` (503), `server_error` (500, без трасування поза `APP_DEBUG`).

Єдина форма для 500 діє лише за `APP_DEBUG=false`; з `APP_DEBUG=true` Laravel віддає стандартний вивід із трасуванням.

## Завантаження книг (до 200 МБ)

Типові `upload_max_filesize` і `post_max_size` у PHP (2–8 МБ) занадто малі. Для `POST /api/v1/projects` задайте в `php.ini` (для Herd — Settings → PHP → Max file upload size або `php.ini` активної версії) щонайменше `upload_max_filesize = 200M` і `post_max_size = 210M`; для `php artisan serve` — те саме в CLI-`php.ini`. Системну конфігурацію PHP репозиторій не змінює. Файл не зберігається: Laravel стрімить тимчасовий файл PHP у Python.

## Кеш даних книги

Дані книги (`graph`, `report`, `skills`) кешуються без терміну (`Cache::rememberForever`) і скидаються лише вебхуком `done`. Якщо на старому запуску вручну виконали `al skills` (чи інший перерахунок у Python) без вебхука, очистіть кеш: `php artisan cache:forget project:{id}:skills` (аналогічно `:graph`, `:report`) або `php artisan cache:clear`. Картка теми (`sphere`) живе годину.

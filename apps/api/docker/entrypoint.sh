#!/bin/sh
# Кешує конфіг і маршрути з поточних змінних оточення (вони відомі лише під час запуску
# контейнера), потім виконує команду сервісу: HTTP, чергу, Reverb або міграції.
set -e

for var in APP_KEY AL_SERVICE_TOKEN AL_WEBHOOK_SECRET REVERB_APP_ID REVERB_APP_KEY REVERB_APP_SECRET; do
  eval "value=\${$var:-}"
  if [ -z "$value" ]; then
    echo "$var не задано: заповніть його в .env (див. docs/deploy.md)" >&2
    exit 1
  fi
done

php artisan config:cache >/dev/null
php artisan route:cache >/dev/null
php artisan event:cache >/dev/null

exec "$@"

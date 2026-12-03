#!/bin/sh
# Ролі для схем knowledge (Python-сервіс) та app (Laravel). Паролі беруться зі змінних
# оточення контейнера; типові значення — лише для локальної розробки.
set -e

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v knowledge_pw="${AL_KNOWLEDGE_DB_PASSWORD:-al_knowledge}" \
  -v app_pw="${AL_APP_DB_PASSWORD:-al_app}" <<'SQL'
CREATE ROLE al_knowledge WITH LOGIN PASSWORD :'knowledge_pw';
CREATE ROLE al_app WITH LOGIN PASSWORD :'app_pw';
SQL

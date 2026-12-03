#!/bin/sh
# Пише config.js із ключем Reverb із середовища: ключ не вшивається в збірку.
set -eu

# Екранування для рядка JSON: \ і ".
key=$(printf '%s' "${REVERB_APP_KEY:-}" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g')
printf 'window.AL_CONFIG={"reverbKey":"%s"}\n' "$key" > /usr/share/nginx/html/config.js

exec nginx -g 'daemon off;'

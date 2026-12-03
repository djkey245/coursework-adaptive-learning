# Laravel API: один образ для HTTP (FrankenPHP), черги (`queue:work`), Reverb (`reverb:start`)
# і міграцій (`migrate --force`) — команда задається в docker-compose.yml.
FROM dunglas/frankenphp:1.9-php8.4-bookworm

RUN install-php-extensions pdo_pgsql pcntl intl zip opcache bcmath @composer

ENV SERVER_NAME=":8000" \
    APP_ENV=production \
    APP_DEBUG=false \
    LOG_CHANNEL=stderr \
    COMPOSER_ALLOW_SUPERUSER=1

WORKDIR /app

# Залежності окремим шаром: кешується, доки не змінився composer.lock.
COPY composer.json composer.lock ./
RUN composer install --no-dev --no-scripts --no-autoloader --prefer-dist --no-interaction

COPY . .
RUN rm -f bootstrap/cache/*.php \
    && composer dump-autoload --no-dev --optimize --classmap-authoritative \
    && php artisan package:discover --ansi \
    && cp "$PHP_INI_DIR/php.ini-production" "$PHP_INI_DIR/php.ini"

# Ліміти завантаження книги (≤ 200 МБ, ADR/README) і продакшн-opcache.
COPY docker/php.ini "$PHP_INI_DIR/conf.d/zz-app.ini"
COPY docker/entrypoint.sh /usr/local/bin/app-entrypoint
RUN chmod +x /usr/local/bin/app-entrypoint

RUN useradd --create-home --uid 10002 app \
    && chown -R app:app storage bootstrap/cache /data /config
USER app

EXPOSE 8000 8080
ENTRYPOINT ["app-entrypoint"]
CMD ["frankenphp", "php-server", "--root", "public", "--listen", ":8000"]

<?php

use App\Http\ApiError;
use App\Knowledge\KnowledgeException;
use Illuminate\Auth\AuthenticationException;
use Illuminate\Database\Eloquent\ModelNotFoundException;
use Illuminate\Foundation\Application;
use Illuminate\Foundation\Configuration\Exceptions;
use Illuminate\Foundation\Configuration\Middleware;
use Illuminate\Http\Request;
use Illuminate\Validation\ValidationException;
use Symfony\Component\HttpKernel\Exception\HttpExceptionInterface;
use Symfony\Component\HttpKernel\Exception\NotFoundHttpException;

return Application::configure(basePath: dirname(__DIR__))
    ->withRouting(
        web: __DIR__.'/../routes/web.php',
        api: __DIR__.'/../routes/api.php',
        commands: __DIR__.'/../routes/console.php',
        health: '/up',
    )
    // /broadcasting/auth для SPA: сесія Sanctum (stateful) або токен.
    ->withBroadcasting(__DIR__.'/../routes/channels.php', ['middleware' => ['api', 'auth:sanctum']])
    ->withMiddleware(function (Middleware $middleware): void {
        // Cookie-сесія для SPA (stateful-домени) і токен для мобілки на тих самих маршрутах.
        $middleware->statefulApi();
    })
    ->withExceptions(function (Exceptions $exceptions): void {
        // Єдина форма помилки {code, message, details} для всіх JSON-запитів API.
        $exceptions->shouldRenderJsonWhen(fn (Request $request) => $request->is('api/*') || $request->expectsJson());

        $exceptions->render(fn (ValidationException $e) => ApiError::response(
            'validation_error', 'Дані не пройшли перевірку', $e->errors(), 422,
        ));
        $exceptions->render(fn (AuthenticationException $e) => ApiError::response(
            'unauthorized', 'Потрібна автентифікація', [], 401,
        ));
        $exceptions->render(fn (ModelNotFoundException|NotFoundHttpException $e) => ApiError::response(
            'not_found', 'Не знайдено', [], 404,
        ));
        $exceptions->render(fn (KnowledgeException $e) => ApiError::response(
            $e->errorCode, $e->getMessage(), $e->details, $e->status,
        ));
        $exceptions->render(function (HttpExceptionInterface $e) {
            [$code, $message] = match ($e->getStatusCode()) {
                401 => ['unauthorized', 'Потрібна автентифікація'],
                403 => ['forbidden', 'Доступ заборонено'],
                405 => ['method_not_allowed', 'Метод не підтримується'],
                409 => ['conflict', 'Конфлікт стану'],
                422 => ['validation_error', 'Дані не пройшли перевірку'],
                429 => ['too_many_requests', 'Забагато запитів'],
                default => ['http_error', 'Помилка запиту'],
            };

            return ApiError::response($code, $message, [], $e->getStatusCode());
        });
        // Решта — 500 без трасування; з APP_DEBUG лишаємо стандартний вивід Laravel.
        $exceptions->render(function (Throwable $e) {
            if (config('app.debug')) {
                return null;
            }

            return ApiError::response('server_error', 'Внутрішня помилка сервера', [], 500);
        });
    })->create();

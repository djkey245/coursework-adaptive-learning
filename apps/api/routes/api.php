<?php

use App\Http\Controllers\AuthController;
use App\Http\Controllers\BookDataController;
use App\Http\Controllers\EditController;
use App\Http\Controllers\HealthController;
use App\Http\Controllers\KnowledgeWebhookController;
use App\Http\Controllers\KnownController;
use App\Http\Controllers\PlanController;
use App\Http\Controllers\ProjectController;
use App\Http\Controllers\QuizController;
use App\Http\Controllers\RoadmapController;
use App\Http\Controllers\TopicCheckController;
use App\Http\Middleware\VerifyKnowledgeSignature;
use Illuminate\Support\Facades\Route;

// Вебхук Python: без auth і сесії, автентифікація — підписом; поза /v1.
Route::post('/internal/knowledge/webhook', KnowledgeWebhookController::class)
    ->middleware([VerifyKnowledgeSignature::class, 'throttle:600,1']);

Route::prefix('v1')->group(function () {
    Route::get('/health', HealthController::class);

    Route::post('/auth/code', [AuthController::class, 'requestCode']);
    Route::post('/auth/verify', [AuthController::class, 'verify']);

    Route::middleware('auth:sanctum')->group(function () {
        Route::post('/auth/logout', [AuthController::class, 'logout']);
        Route::get('/me', [AuthController::class, 'me']);

        Route::get('/projects', [ProjectController::class, 'index']);
        Route::post('/projects', [ProjectController::class, 'store']);
        // whereUuid: нечинний id — 404, а не 500 від Postgres.
        Route::whereUuid('id')->group(function () {
            Route::get('/projects/{id}', [ProjectController::class, 'show']);
            Route::patch('/projects/{id}', [ProjectController::class, 'update']);
            Route::delete('/projects/{id}', [ProjectController::class, 'destroy']);
            Route::post('/projects/{id}/retry', [ProjectController::class, 'retry']);
            Route::post('/projects/{id}/reprocess', [ProjectController::class, 'reprocess']);

            Route::get('/projects/{id}/graph', [BookDataController::class, 'graph']);
            Route::get('/projects/{id}/report', [BookDataController::class, 'report']);
            Route::get('/projects/{id}/skills', [BookDataController::class, 'skills']);
            Route::get('/projects/{id}/spheres/{sphere}', [BookDataController::class, 'sphere'])->whereUuid('sphere');
            Route::get('/projects/{id}/pages', [BookDataController::class, 'pages']);
            Route::get('/projects/{id}/pages.pdf', [BookDataController::class, 'pagesPdf']);
            Route::post('/projects/{id}/spheres/{sphere}/check', [TopicCheckController::class, 'start'])->whereUuid('sphere');
            Route::post('/projects/{id}/checks/{check}/answer', [TopicCheckController::class, 'answer'])->whereUuid('check');

            Route::get('/projects/{id}/plan', [PlanController::class, 'show']);
            Route::put('/projects/{id}/plan', [PlanController::class, 'update']);
            Route::get('/projects/{id}/chapters', [PlanController::class, 'chapters']);
            Route::get('/projects/{id}/quiz', [QuizController::class, 'show']);
            Route::post('/projects/{id}/quiz/answer', [QuizController::class, 'answer']);
            Route::post('/projects/{id}/quiz/more', [QuizController::class, 'more']);
            Route::post('/projects/{id}/quiz/finish', [QuizController::class, 'finish']);
            Route::post('/projects/{id}/known', KnownController::class);
            Route::get('/projects/{id}/roadmap', [RoadmapController::class, 'show']);
            Route::post('/projects/{id}/edits/preview', [EditController::class, 'preview']);
            Route::post('/projects/{id}/edits/{preview}/apply', [EditController::class, 'apply'])->whereUuid('preview');
        });
    });
});

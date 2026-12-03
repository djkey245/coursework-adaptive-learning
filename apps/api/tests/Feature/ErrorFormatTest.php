<?php

use App\Http\ApiError;
use App\Knowledge\KnowledgeException;
use Illuminate\Support\Facades\Route;

it('невідомий маршрут повертає 404 not_found', function () {
    $this->getJson('/api/v1/nope')
        ->assertNotFound()
        ->assertExactJson(['code' => 'not_found', 'message' => 'Не знайдено', 'details' => []]);
});

it('помилка валідації повертає 422 validation_error з полями у details', function () {
    Route::post('/api/v1/_test/validate', fn () => request()->validate(['email' => 'required|email']));

    $this->postJson('/api/v1/_test/validate', [])
        ->assertStatus(422)
        ->assertJsonPath('code', 'validation_error')
        ->assertJsonStructure(['code', 'message', 'details' => ['email']]);
});

it('неавтентифікований запит повертає 401 unauthorized', function () {
    Route::get('/api/v1/_test/auth', fn () => 'ok')->middleware('auth:sanctum');

    $this->getJson('/api/v1/_test/auth')
        ->assertUnauthorized()
        ->assertJsonPath('code', 'unauthorized');
});

it('KnowledgeException віддає свій код і статус', function () {
    Route::get('/api/v1/_test/knowledge', fn () => throw new KnowledgeException('run_not_ready', 'Не готово', ['x' => 1], 409));

    $this->getJson('/api/v1/_test/knowledge')
        ->assertStatus(409)
        ->assertExactJson(['code' => 'run_not_ready', 'message' => 'Не готово', 'details' => ['x' => 1]]);
});

it('непередбачена помилка — 500 server_error без трасування', function () {
    config(['app.debug' => false]);
    Route::get('/api/v1/_test/boom', fn () => throw new RuntimeException('секрет'));

    $this->getJson('/api/v1/_test/boom')
        ->assertStatus(500)
        ->assertJsonPath('code', 'server_error')
        ->assertJsonMissingPath('trace')
        ->assertJsonMissing(['message' => 'секрет']);
});

it('ApiError::response збирає єдину форму', function () {
    $r = ApiError::response('conflict', 'Конфлікт', ['a' => 1], 409);

    expect($r->getStatusCode())->toBe(409)
        ->and($r->getData(true))->toBe(['code' => 'conflict', 'message' => 'Конфлікт', 'details' => ['a' => 1]]);
});

it('HttpException виводить код зі статусу', function (int $status, string $code) {
    Route::get('/api/v1/_test/http', fn () => abort($status));

    $this->getJson('/api/v1/_test/http')->assertStatus($status)->assertJsonPath('code', $code);
})->with([
    [401, 'unauthorized'],
    [403, 'forbidden'],
    [409, 'conflict'],
    [422, 'validation_error'],
    [418, 'http_error'],
]);

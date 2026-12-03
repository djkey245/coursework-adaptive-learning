<?php

use Illuminate\Http\Client\ConnectionException;
use Illuminate\Support\Facades\Http;

beforeEach(function () {
    config(['knowledge.url' => 'http://knowledge.test', 'knowledge.token' => 't']);
});

it('повертає app, db і knowledge=true, коли все працює', function () {
    Http::fake(['knowledge.test/v1/health' => Http::response(['status' => 'ok'])]);

    $this->getJson('/api/v1/health')
        ->assertOk()
        ->assertExactJson(['app' => true, 'db' => true, 'knowledge' => true]);
});

it('knowledge=false, коли Python недоступний', function () {
    Http::fake(fn () => throw new ConnectionException('refused'));

    $this->getJson('/api/v1/health')
        ->assertOk()
        ->assertExactJson(['app' => true, 'db' => true, 'knowledge' => false]);
});

it('knowledge=false, коли Python відповів помилкою', function () {
    Http::fake(['knowledge.test/*' => Http::response(['code' => 'unauthorized', 'message' => 'x', 'details' => []], 401)]);

    $this->getJson('/api/v1/health')->assertOk()->assertJsonPath('knowledge', false);
});

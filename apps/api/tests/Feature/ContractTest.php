<?php

use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Artisan;

// Експорт читає схему БД (типи полів моделей), тож таблиці мають існувати.
uses(RefreshDatabase::class);

const CONTRACT_FILE = __DIR__.'/../../../../docs/api/app-v1.openapi.json';

function freshExport(): string
{
    $path = tempnam(sys_get_temp_dir(), 'openapi');
    Artisan::call('scramble:export', ['--path' => $path]);
    $json = file_get_contents($path);
    unlink($path);

    return $json;
}

it('контракт у docs/api збігається зі свіжим експортом Scramble', function () {
    expect(CONTRACT_FILE)->toBeFile();
    expect(freshExport())->toBe(file_get_contents(CONTRACT_FILE));
})->note('Оновити (на БД з міграціями): DB_DATABASE=al_test php artisan scramble:export --path=../../docs/api/app-v1.openapi.json');

it('контракт містить маршрути /api/v1', function () {
    $paths = array_keys(json_decode(freshExport(), true)['paths']);

    expect($paths)->toContain('/v1/health', '/v1/auth/code', '/v1/projects', '/v1/projects/{id}/roadmap');
});

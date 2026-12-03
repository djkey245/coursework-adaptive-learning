<?php

use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\Request;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\Http;

beforeEach(function () {
    config([
        'knowledge.url' => 'http://knowledge.test',
        'knowledge.token' => 'service-token',
    ]);
});

it('надсилає Bearer-токен сервісу', function () {
    Http::fake(['knowledge.test/*' => Http::response(['run_id' => 'r1', 'status' => 'running'])]);

    $run = app(KnowledgeClient::class)->getRun('r1');

    expect($run['status'])->toBe('running');
    Http::assertSent(fn (Request $r) => $r->hasHeader('Authorization', 'Bearer service-token')
        && $r->url() === 'http://knowledge.test/v1/runs/r1');
});

it('є singleton у контейнері', function () {
    expect(app(KnowledgeClient::class))->toBe(app(KnowledgeClient::class));
});

it('перетворює помилку Python на KnowledgeException (run_not_ready стає not_ready)', function () {
    Http::fake(['knowledge.test/*' => Http::response(
        ['code' => 'run_not_ready', 'message' => 'Запуск ще не готовий', 'details' => ['status' => 'running']],
        409,
    )]);

    try {
        app(KnowledgeClient::class)->graph('r1');
        $this->fail('Очікувався KnowledgeException');
    } catch (KnowledgeException $e) {
        expect($e->errorCode)->toBe('not_ready')
            ->and($e->status)->toBe(409)
            ->and($e->details)->toBe(['status' => 'running'])
            ->and($e->getMessage())->toBe('Запуск ще не готовий');
    }
});

it('401/403 від Python стає knowledge_auth_failed 502, а не 401', function (int $status) {
    Http::fake(['knowledge.test/*' => Http::response(['code' => 'unauthorized', 'message' => 'Токен', 'details' => []], $status)]);

    try {
        app(KnowledgeClient::class)->getRun('r1');
        $this->fail('Очікувався KnowledgeException');
    } catch (KnowledgeException $e) {
        expect($e->errorCode)->toBe('knowledge_auth_failed')->and($e->status)->toBe(502);
    }
})->with([401, 403]);

it('мережева помилка стає knowledge_unavailable 503', function () {
    Http::fake(fn () => throw new ConnectionException('refused'));

    try {
        app(KnowledgeClient::class)->getRun('r1');
        $this->fail('Очікувався KnowledgeException');
    } catch (KnowledgeException $e) {
        expect($e->errorCode)->toBe('knowledge_unavailable')->and($e->status)->toBe(503);
    }
});

it('відповідь без форми помилки стає knowledge_error зі статусом Python', function () {
    Http::fake(['knowledge.test/*' => Http::response('boom', 502)]);

    try {
        app(KnowledgeClient::class)->report('r1');
        $this->fail('Очікувався KnowledgeException');
    } catch (KnowledgeException $e) {
        expect($e->errorCode)->toBe('knowledge_error')->and($e->status)->toBe(502);
    }
});

it('createRun шле multipart з файлом-потоком, назвою й профілем', function () {
    $sent = [];
    Http::fake(function (Request $r) use (&$sent) {
        // потік читаємо під час запиту — після відповіді клієнт його закриває
        foreach ($r->data() as $part) {
            $sent[$part['name']] = is_resource($part['contents'])
                ? stream_get_contents($part['contents'], -1, 0)
                : $part['contents'];
            $sent['_file_is_stream'] = ($sent['_file_is_stream'] ?? true) && ($part['name'] !== 'file' || is_resource($part['contents']));
            if ($part['name'] === 'file') {
                $sent['_filename'] = $part['filename'];
            }
        }
        $sent['_url'] = $r->url();
        $sent['_multipart'] = $r->isMultipart();

        return Http::response(['run_id' => 'r2'], 202);
    });

    $file = UploadedFile::fake()->createWithContent('book.txt', 'Текст книги');
    $run = app(KnowledgeClient::class)->createRun($file, 'Книга', 'humanities');

    expect($run['run_id'])->toBe('r2')
        ->and($sent)->toEqual([
            'profile' => 'humanities',
            'title' => 'Книга',
            'file' => 'Текст книги',
            '_file_is_stream' => true,
            '_filename' => 'book.txt',
            '_url' => 'http://knowledge.test/v1/runs',
            '_multipart' => true,
        ]);
});

it('методи шлють правильний HTTP-метод на правильний маршрут', function (string $method, string $verb, string $path, array $args) {
    Http::fake(['knowledge.test/*' => Http::response(['ok' => true])]);

    app(KnowledgeClient::class)->{$method}(...$args);

    Http::assertSent(function (Request $r) use ($verb, $path, $args) {
        $isPost = $verb === 'POST';
        $body = end($args);

        return $r->method() === $verb
            && $r->url() === 'http://knowledge.test'.$path
            && (! $isPost || $r->hasHeader('Content-Type', 'application/json'))
            && (! ($isPost && is_array($body) && $body !== []) || $r->data() === $body);
    });
})->with([
    'retry' => ['retry', 'POST', '/v1/runs/r1/retry', ['r1']],
    'graph' => ['graph', 'GET', '/v1/runs/r1/graph', ['r1']],
    'report' => ['report', 'GET', '/v1/runs/r1/report', ['r1']],
    'skills' => ['skills', 'GET', '/v1/runs/r1/skills', ['r1']],
    'sphere' => ['sphere', 'GET', '/v1/runs/r1/spheres/s1', ['r1', 's1']],
    'targets' => ['targets', 'POST', '/v1/runs/r1/targets', ['r1', ['a' => 1]]],
    'quizBatch' => ['quizBatch', 'POST', '/v1/runs/r1/quiz/batch', ['r1', ['goal' => 'g']]],
    'roadmap' => ['roadmap', 'POST', '/v1/runs/r1/roadmap', ['r1', []]],
    'editsPreview' => ['editsPreview', 'POST', '/v1/runs/r1/edits/preview', ['r1', []]],
]);

it('LLM-виклики йдуть з llm_timeout, решта — зі звичайним', function (string $method, array $args, int $expected) {
    config(['knowledge.timeout' => 30, 'knowledge.upload_timeout' => 120, 'knowledge.llm_timeout' => 90]);
    app()->forgetInstance(KnowledgeClient::class);
    $timeout = null;
    Http::fake(function (Request $r, array $options) use (&$timeout) {
        $timeout = $options['timeout'] ?? null;

        return Http::response(['ok' => true]);
    });

    app(KnowledgeClient::class)->{$method}(...$args);

    expect($timeout)->toEqual($expected);
})->with([
    'targets' => ['targets', ['r1', ['goal' => 'g']], 90],
    'quizBatch' => ['quizBatch', ['r1', ['goal' => 'g']], 90],
    'roadmap' => ['roadmap', ['r1', []], 90],
    'editsPreview' => ['editsPreview', ['r1', []], 90],
    'getRun' => ['getRun', ['r1'], 30],
    'retry' => ['retry', ['r1'], 30],
]);

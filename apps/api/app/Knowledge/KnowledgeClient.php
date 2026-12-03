<?php

namespace App\Knowledge;

use Illuminate\Http\Client\ConnectionException;
use Illuminate\Http\Client\PendingRequest;
use Illuminate\Http\Client\Response;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\Http;

/** HTTP-клієнт до Python knowledge-сервісу (маршрути /v1, Bearer-токен). */
class KnowledgeClient
{
    public function __construct(
        private readonly string $url,
        private readonly ?string $token,
        private readonly int $timeout = 30,
        private readonly int $uploadTimeout = 120,
        private readonly int $llmTimeout = 90,
    ) {}

    /** @return array<string, mixed> */
    public function createRun(UploadedFile $file, ?string $title, string $profile): array
    {
        // Потік замість getContent(): книга не вантажиться в пам'ять цілком.
        $stream = fopen($file->getRealPath(), 'r');
        $request = $this->http($this->uploadTimeout)->attach(
            'file',
            $stream,
            $file->getClientOriginalName(),
        );

        $fields = ['profile' => $profile];
        if ($title !== null) {
            $fields['title'] = $title;
        }

        try {
            return $this->send(fn () => $request->post('/v1/runs', $fields));
        } finally {
            if (is_resource($stream)) {
                fclose($stream);
            }
        }
    }

    /** @return array<string, mixed> */
    public function getRun(string $runId): array
    {
        return $this->get("/v1/runs/{$runId}");
    }

    /** @return array<string, mixed> */
    public function retry(string $runId): array
    {
        return $this->post("/v1/runs/{$runId}/retry");
    }

    /** @return array<string, mixed> */
    public function graph(string $runId): array
    {
        return $this->get("/v1/runs/{$runId}/graph");
    }

    /** @return array<string, mixed> */
    public function report(string $runId): array
    {
        return $this->get("/v1/runs/{$runId}/report");
    }

    /** @return array<string, mixed> */
    public function skills(string $runId): array
    {
        return $this->get("/v1/runs/{$runId}/skills");
    }

    /** @return array<string, mixed> */
    public function pages(string $runId, int $start, int $end): array
    {
        return $this->send(fn () => $this->http()->get("/v1/runs/{$runId}/pages", ['start' => $start, 'end' => $end]));
    }

    /** Сторінки оригінального PDF окремим документом (байти PDF). */
    public function pagesPdf(string $runId, int $start, int $end): string
    {
        $response = $this->raw(fn () => $this->http()->accept('application/pdf')->get(
            "/v1/runs/{$runId}/pages.pdf",
            ['start' => $start, 'end' => $end],
        ));

        return $response->body();
    }

    /** @return array<string, mixed> */
    public function sphere(string $runId, string $sphereId): array
    {
        return $this->get("/v1/runs/{$runId}/spheres/{$sphereId}");
    }

    /**
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    public function targets(string $runId, array $body): array
    {
        return $this->post("/v1/runs/{$runId}/targets", $body, $this->llmTimeout);
    }

    /**
     * Короткий квіз за темою готової книги (із `correct_index`; назовні його не віддаємо).
     *
     * @param  array{size?: int}  $body
     * @return array<string, mixed>
     */
    public function topicQuiz(string $runId, string $sphereId, array $body): array
    {
        return $this->post("/v1/runs/{$runId}/spheres/{$sphereId}/quiz", $body, $this->llmTimeout);
    }

    /**
     * Пакет питань тесту рівня (стан учня приходить у тілі: Python його не зберігає).
     *
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    public function quizBatch(string $runId, array $body): array
    {
        return $this->post("/v1/runs/{$runId}/quiz/batch", $body, $this->llmTimeout);
    }

    /**
     * Розділи першого рівня зі змісту книги (`status: not_ready`, поки змісту ще нема).
     *
     * @return array{status: string, chapters: array<int, array{anchor: string, title: string}>}
     */
    public function chapters(string $runId): array
    {
        /** @var array{status: string, chapters: array<int, array{anchor: string, title: string}>} */
        return $this->get("/v1/runs/{$runId}/quiz/chapters");
    }

    /**
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    public function roadmap(string $runId, array $body): array
    {
        return $this->post("/v1/runs/{$runId}/roadmap", $body, $this->llmTimeout);
    }

    /**
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    public function editsPreview(string $runId, array $body): array
    {
        return $this->post("/v1/runs/{$runId}/edits/preview", $body, $this->llmTimeout);
    }

    /** Чи відповідає Python на /v1/health (короткий тайм-аут, без винятків). */
    public function isHealthy(int $timeout): bool
    {
        try {
            return $this->http($timeout)->get('/v1/health')->successful();
        } catch (\Throwable) {
            return false;
        }
    }

    /** @return array<string, mixed> */
    private function get(string $path): array
    {
        return $this->send(fn () => $this->http()->get($path));
    }

    /**
     * @param  array<string, mixed>  $body
     * @return array<string, mixed>
     */
    private function post(string $path, array $body = [], ?int $timeout = null): array
    {
        return $this->send(fn () => $this->http($timeout)->asJson()->post($path, $body === [] ? new \stdClass : $body));
    }

    private function http(?int $timeout = null): PendingRequest
    {
        return Http::baseUrl($this->url)
            ->withToken((string) $this->token)
            ->acceptJson()
            ->timeout($timeout ?? $this->timeout);
    }

    /**
     * @param  callable(): Response  $call
     * @return array<string, mixed>
     */
    private function send(callable $call): array
    {
        return (array) $this->raw($call)->json();
    }

    /**
     * Виклик із перетворенням помилок Python на KnowledgeException; тіло відповіді — як є.
     *
     * @param  callable(): Response  $call
     */
    private function raw(callable $call): Response
    {
        try {
            $response = $call();
        } catch (ConnectionException) {
            throw new KnowledgeException('knowledge_unavailable', 'Сервіс знань недоступний', [], 503);
        }

        if ($response->failed()) {
            // 401/403 від Python — розбіжність сервісного токена, а не сесія користувача:
            // назовні віддаємо 502, щоб SPA не вважало це завершеною сесією.
            if (in_array($response->status(), [401, 403], true)) {
                throw new KnowledgeException('knowledge_auth_failed', 'Сервіс знань відхилив службовий токен', [], 502);
            }

            $body = $response->json();
            if (is_array($body) && isset($body['code'], $body['message'])) {
                // Для учня «запуск не готовий» — це 409 not_ready (єдиний код на всіх маршрутах).
                $code = (string) $body['code'] === 'run_not_ready' ? 'not_ready' : (string) $body['code'];
                throw new KnowledgeException(
                    $code,
                    (string) $body['message'],
                    (array) ($body['details'] ?? []),
                    $response->status(),
                );
            }

            throw new KnowledgeException('knowledge_error', 'Сервіс знань повернув помилку', [], $response->status());
        }

        return $response;
    }
}

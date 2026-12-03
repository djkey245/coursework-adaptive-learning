<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\FindsOwnProject;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use App\Models\Project;
use App\Support\JsonObjects;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Facades\Cache;

/** Кешовані проксі даних книги з Python для екранів SPA (лише для готової книги). */
class BookDataController extends Controller
{
    use FindsOwnProject;

    /** Картка теми живе годину: правки графа без вебхука не повинні застарівати надовго. */
    private const SPHERE_TTL_SECONDS = 3600;

    public function __construct(private readonly KnowledgeClient $knowledge) {}

    public function graph(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);

        return response()->json(Cache::rememberForever(
            "project:{$project->id}:graph",
            fn () => $this->knowledge->graph($project->book->run_id),
        ));
    }

    public function report(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);

        // Порожній unit_types (`{}` у Python) після json_decode став би `[]` — повертаємо об'єктом.
        return response()->json(JsonObjects::restore(Cache::rememberForever(
            "project:{$project->id}:report",
            fn () => $this->knowledge->report($project->book->run_id),
        ), ['unit_types']));
    }

    public function skills(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);

        return response()->json(Cache::rememberForever(
            "project:{$project->id}:skills",
            fn () => $this->knowledge->skills($project->book->run_id),
        ));
    }

    public function sphere(Request $request, string $id, string $sphere): JsonResponse
    {
        $project = $this->readyProject($request, $id);

        return response()->json(Cache::remember(
            "project:{$project->id}:sphere:{$sphere}",
            self::SPHERE_TTL_SECONDS,
            fn () => $this->knowledge->sphere($project->book->run_id, $sphere),
        ));
    }

    /** Текст сторінок `[start; end]` для читалки (EPUB або запасний режим без PDF). */
    public function pages(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);
        [$start, $end] = $this->range($request);

        return response()->json(Cache::remember(
            "project:{$project->id}:pages:{$start}-{$end}",
            self::SPHERE_TTL_SECONDS,
            fn () => $this->knowledge->pages($project->book->run_id, $start, $end),
        ));
    }

    /** Сторінки оригінального PDF: читалка показує їх із рисунками й версткою. */
    public function pagesPdf(Request $request, string $id): Response
    {
        $project = $this->readyProject($request, $id);
        [$start, $end] = $this->range($request);

        return response($this->knowledge->pagesPdf($project->book->run_id, $start, $end), 200, [
            'Content-Type' => 'application/pdf',
            'Cache-Control' => 'private, max-age=86400',
        ]);
    }

    /** @return array{int, int} */
    private function range(Request $request): array
    {
        $data = $request->validate([
            'start' => ['required', 'integer', 'min:1'],
            'end' => ['required', 'integer', 'gte:start'],
        ]);

        return [(int) $data['start'], (int) $data['end']];
    }

    /** Книга ще не оброблена — 409 без звернення до Python. */
    private function readyProject(Request $request, string $id): Project
    {
        $project = $this->find($request, $id);
        if ($project->book->status !== 'done') {
            throw $this->notReady();
        }

        return $project;
    }

    private function notReady(): KnowledgeException
    {
        return new KnowledgeException('not_ready', 'Книга ще обробляється: дані будуть доступні після завершення', [], 409);
    }
}

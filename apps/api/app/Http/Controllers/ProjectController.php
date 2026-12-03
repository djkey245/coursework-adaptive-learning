<?php

namespace App\Http\Controllers;

use App\Http\ApiError;
use App\Http\Controllers\Concerns\FindsOwnProject;
use App\Http\Resources\ProjectResource;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use App\Knowledge\ProgressSync;
use App\Models\Project;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Log;

class ProjectController extends Controller
{
    use FindsOwnProject;

    /** Помилки Python, які учню віддаються як 422 (§4.10 п. 8). */
    private const UPLOAD_ERRORS = [
        'book_too_large' => 'book_too_large',
        'payload_too_large' => 'book_too_large',
        'scan_not_supported' => 'scan_not_supported',
        'unsupported_format' => 'unsupported_format',
        'cost_over_limit' => 'cost_over_limit',
    ];

    /** Скільки секунд прогрес вважається свіжим і не наздоганяється через Python. */
    private const CATCH_UP_AFTER_SECONDS = 30;

    public function __construct(
        private readonly KnowledgeClient $knowledge,
        private readonly ProgressSync $sync,
    ) {}

    public function index(Request $request): JsonResponse
    {
        $projects = $request->user()->projects()->with(['book', 'plan'])->latest()->get();

        return response()->json(['data' => ProjectResource::collection($projects)->resolve($request)]);
    }

    public function store(Request $request): JsonResponse
    {
        $data = $request->validate([
            'file' => ['required', 'file', 'mimes:pdf,epub', 'max:204800'],
            'title' => ['nullable', 'string', 'max:255'],
            'profile' => ['nullable', 'in:auto,default,humanities'],
        ]);

        $file = $request->file('file');
        $title = $data['title'] ?? null;

        try {
            $run = $this->knowledge->createRun($file, $title, $data['profile'] ?? 'auto');
        } catch (KnowledgeException $e) {
            if (isset(self::UPLOAD_ERRORS[$e->errorCode])) {
                throw new KnowledgeException(self::UPLOAD_ERRORS[$e->errorCode], $e->getMessage(), $e->details, 422);
            }
            throw $e;
        }

        $progress = (array) ($run['progress'] ?? []);
        $project = DB::transaction(function () use ($request, $file, $title, $run, $progress) {
            $project = Project::create([
                'user_id' => $request->user()->id,
                'title' => $title ?: self::titleFromFileName($file->getClientOriginalName()),
            ]);
            $project->book()->create([
                'run_id' => $run['run_id'],
                'book_id' => $run['book_id'],
                'position' => 0,
                'profile' => $run['profile']['value'],
                'p_humanities' => $run['profile']['p_humanities'] ?? null,
                'estimate' => $run['estimate'],
                'status' => $progress['status'] ?? 'pending',
                'progress' => $progress,
                'progress_seq' => (int) ($progress['seq'] ?? 0),
                'progress_at' => now(),
            ]);

            return $project;
        });

        return (new ProjectResource($project->load('book')))->response()->setStatusCode(201);
    }

    public function show(Request $request, string $id): ProjectResource
    {
        $project = $this->find($request, $id);
        $book = $project->book;

        $stale = ! in_array($book->status, ['done', 'failed'], true)
            && $book->progress_at->lt(now()->subSeconds(self::CATCH_UP_AFTER_SECONDS));
        if ($stale) {
            try {
                $applied = $this->sync->apply($book, $this->knowledge->getRun($book->run_id));
                if (! $applied) {
                    // Python віддав той самий чи старіший seq: не опитуємо його при кожному GET.
                    $this->sync->touch($book);
                }
            } catch (KnowledgeException $e) {
                // Наздоганяння — best effort: віддаємо збережений прогрес (без токенів і тіла відповіді).
                Log::warning('Не вдалося наздогнати прогрес запуску', [
                    'project_id' => $project->id,
                    'code' => $e->errorCode,
                    'status' => $e->status,
                ]);
            }
        }

        return new ProjectResource($project);
    }

    public function update(Request $request, string $id): ProjectResource
    {
        $project = $this->find($request, $id);
        $data = $request->validate(['title' => ['required', 'string', 'max:255']]);
        $project->update($data);

        return new ProjectResource($project);
    }

    public function destroy(Request $request, string $id): JsonResponse
    {
        $this->find($request, $id)->delete();

        return response()->json(null, 204);
    }

    public function retry(Request $request, string $id): ProjectResource
    {
        $project = $this->find($request, $id);
        $this->sync->apply($project->book, $this->knowledge->retry($project->book->run_id));

        return new ProjectResource($project);
    }

    public function reprocess(Request $request, string $id): JsonResponse
    {
        $this->find($request, $id);

        return ApiError::response(
            'reupload_required',
            'Файл книги не зберігається: завантажте книгу знову, щоб обробити її з іншим профілем',
            [],
            409,
        );
    }

    /** Назва з імені файлу: `_` — це пробіли, зайві пробіли стискаються. */
    private static function titleFromFileName(string $name): string
    {
        $base = str_replace('_', ' ', pathinfo($name, PATHINFO_FILENAME));
        $title = trim((string) preg_replace('/\s+/u', ' ', $base));

        return $title !== '' ? $title : 'Книга';
    }
}

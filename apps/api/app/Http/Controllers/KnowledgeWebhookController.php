<?php

namespace App\Http\Controllers;

use App\Events\ProjectProgressUpdated;
use App\Knowledge\ProgressSync;
use App\Models\ProjectBook;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Str;

/** Приймає підписаний RunProgress від Python (підпис перевіряє VerifyKnowledgeSignature). */
class KnowledgeWebhookController extends Controller
{
    public function __invoke(Request $request, ProgressSync $sync): Response
    {
        $event = json_decode($request->getContent(), true);
        $runId = is_array($event) ? ($event['run_id'] ?? null) : null;

        // Невідомий чи зіпсований запуск не повторюємо: 4xx/5xx змусили б Python слати знову.
        if (! is_string($runId) || ! Str::isUuid($runId) || ! isset($event['seq'])) {
            return response()->noContent();
        }

        $pb = ProjectBook::where('run_id', $runId)->first();

        if ($pb === null || ! $sync->apply($pb, $event)) {
            return response()->noContent();
        }

        if (($event['status'] ?? null) === 'done') {
            foreach (['graph', 'report', 'skills'] as $key) {
                Cache::forget("project:{$pb->project_id}:{$key}");
            }
        }

        ProjectProgressUpdated::dispatch($pb->project_id, $event);

        return response()->noContent();
    }
}

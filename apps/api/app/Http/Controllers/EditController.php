<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\ResolvesLearnerPlan;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use App\Learner\PlanPayload;
use App\Models\EditPreview;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

/** Правки плану природною мовою: попередній перегляд від LLM і застосування. */
class EditController extends Controller
{
    use ResolvesLearnerPlan;

    public function __construct(private readonly KnowledgeClient $knowledge) {}

    public function preview(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);
        $data = $request->validate(['message' => ['required', 'string', 'min:1', 'max:2000']]);
        $plan = $this->planOf($project);
        $this->requireGoal($plan);

        $out = $this->knowledge->editsPreview($project->book->run_id, PlanPayload::base($plan) + ['message' => $data['message']]);

        if (($out['kind'] ?? null) === 'ops') {
            $edit = EditPreview::create([
                'project_id' => $project->id,
                'payload' => [
                    'overrides_after' => $out['overrides_after'] ?? [],
                    'targets_after' => $out['targets_after'] ?? [],
                    // Знімок входу, на якому рахувалась пропозиція: для виявлення застарілості.
                    'plan_hash' => PlanPayload::hash($plan),
                ],
                'expires_at' => now()->addMinutes(EditPreview::TTL_MINUTES),
            ]);
            $out['preview_id'] = $edit->id;
        }

        return response()->json($out);
    }

    public function apply(Request $request, string $id, string $preview): JsonResponse
    {
        $project = $this->find($request, $id);
        $edit = EditPreview::where('project_id', $project->id)
            ->where('expires_at', '>', now())
            ->findOrFail($preview);
        $plan = $this->planOf($project);

        if (($edit->payload['plan_hash'] ?? null) !== PlanPayload::hash($plan)) {
            $edit->delete();
            throw new KnowledgeException('preview_stale', 'План змінився після пропозиції: запросіть правку ще раз', [], 409);
        }

        $plan->overrides = $edit->payload['overrides_after'] ?? [];
        $plan->targets = array_values($edit->payload['targets_after'] ?? []);
        $plan->invalidateRoadmap();
        $plan->save();
        $edit->delete();

        return response()->json(['overrides' => $plan->overrides, 'targets' => $plan->targets]);
    }
}

<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\ResolvesLearnerPlan;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use App\Learner\PlanPayload;
use App\Learner\QuizState;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;

/** Роадмап учня: Python рахує, Laravel кешує за хешем входу. */
class RoadmapController extends Controller
{
    use ResolvesLearnerPlan;

    public function __construct(private readonly KnowledgeClient $knowledge) {}

    public function show(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);
        $plan = $this->planOf($project);
        $this->requireGoal($plan);

        // Роадмап будується на результатах тесту рівня, тож поки тест триває — 409.
        $quiz = QuizState::from($plan);
        if (! $quiz->finished() && $quiz->status() !== 'unavailable') {
            throw new KnowledgeException('quiz_active', 'Спершу завершіть тест рівня', [], 409);
        }

        // Ціль задали, поки книга оброблялась: targets обчислюємо один раз, коли вона вже готова.
        if ($plan->targets_stale) {
            $out = $this->knowledge->targets($project->book->run_id, ['goal' => $plan->goal]);
            $plan->targets = array_values($out['targets'] ?? []);
            $plan->needs_clarification = (bool) ($out['needs_clarification'] ?? false);
            $plan->targets_stale = false;
            $plan->invalidateRoadmap();
            $plan->save();
        }
        $this->requireGoal($plan, clear: true);

        $hash = PlanPayload::hash($plan);
        if ($plan->roadmap === null || $plan->roadmap_hash !== $hash) {
            $plan->roadmap = $this->knowledge->roadmap($project->book->run_id, PlanPayload::roadmapBody($plan));
            $plan->roadmap_hash = $hash;
            $plan->save();
        }

        return response()->json($plan->roadmap);
    }
}

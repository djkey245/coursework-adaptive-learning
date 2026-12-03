<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\ResolvesLearnerPlan;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Str;

/** «Вже знаю» / «Вивчаю» для однієї чи кількох тем. */
class KnownController extends Controller
{
    use ResolvesLearnerPlan;

    public function __invoke(Request $request, string $id): JsonResponse
    {
        $project = $this->readyProject($request, $id);
        $data = $request->validate([
            'sphere_ids' => ['required', 'array', 'min:1', 'max:200'],
            'sphere_ids.*' => ['required', 'uuid', 'distinct'],
            'known' => ['required', 'boolean'],
        ]);
        $ids = array_values(array_unique(array_map(Str::lower(...), $data['sphere_ids'])));
        $plan = $this->planOf($project);

        $overrides = $plan->overrides ?? [];
        $known = $overrides['known'] ?? [];
        // known:false прибирає лише з known; unknown (з воронки) не чіпаємо.
        $overrides['known'] = $data['known']
            ? array_values(array_unique([...$known, ...$ids]))
            : array_values(array_diff($known, $ids));
        $plan->overrides = $overrides;
        $plan->invalidateRoadmap();
        $plan->save();

        return response()->json(['overrides' => $plan->overrides]);
    }
}

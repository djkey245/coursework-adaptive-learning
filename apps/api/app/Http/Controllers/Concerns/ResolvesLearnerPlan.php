<?php

namespace App\Http\Controllers\Concerns;

use App\Knowledge\KnowledgeException;
use App\Models\LearnerPlan;
use App\Models\Project;
use Illuminate\Http\Request;

/** Спільні перевірки маршрутів плану учня: власник, готова книга, ціль, ясність цілі. */
trait ResolvesLearnerPlan
{
    use FindsOwnProject;

    /** Власний проєкт із готовою книгою, інакше 409 not_ready. */
    private function readyProject(Request $request, string $id): Project
    {
        $project = $this->find($request, $id);
        $this->assertReady($project);

        return $project;
    }

    private function assertReady(Project $project): void
    {
        if ($project->book->status !== 'done') {
            throw new KnowledgeException('not_ready', 'Книга ще обробляється: дані будуть доступні після завершення', [], 409);
        }
    }

    /** План проєкту; якщо рядка ще немає — створюється зі значеннями за замовчуванням. */
    private function planOf(Project $project): LearnerPlan
    {
        return LearnerPlan::firstOrCreate(['project_id' => $project->id])->refresh();
    }

    /** План із заданою ціллю; $clear — ще й перевірка, що ціль уточнена. */
    private function requireGoal(LearnerPlan $plan, bool $clear = false): void
    {
        if ($plan->goal === null || $plan->goal === '') {
            throw new KnowledgeException('plan_required', 'Спершу задайте ціль навчання', [], 409);
        }
        if ($clear && $plan->needs_clarification) {
            throw new KnowledgeException('goal_unclear', 'Ціль потрібно уточнити', [], 409);
        }
    }
}

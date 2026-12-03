<?php

namespace App\Http\Controllers;

use App\Events\QuizUpdated;
use App\Http\Controllers\Concerns\FindsOwnProject;
use App\Jobs\GenerateQuizBatch;
use App\Knowledge\KnowledgeException;
use App\Learner\QuizState;
use App\Models\LearnerPlan;
use App\Models\Project;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

/**
 * Тест рівня під час обробки книги: питання видає Python (через чергу), відповідь оцінює Laravel,
 * `correct_index` і `anchor` назовні не виходять. Книга ще може оброблятись, тож `readyProject` не потрібен.
 */
class QuizController extends Controller
{
    use FindsOwnProject;

    private const MORE_STEP = 4;

    public function show(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);
        $plan = LearnerPlan::firstOrCreate(['project_id' => $project->id])->refresh();

        // Самовідновлення: ціль є, а генерацію ніхто не замовив — стартуємо поки книга в обробці;
        // для вже готової книги тест без невідповідених питань одразу завершуємо.
        $state = QuizState::from($plan);
        $done = $project->book->status === 'done';
        $needsDoneClose = $done && $plan->goal !== null && ! $state->finished() && $state->unansweredCount() === 0
            && in_array($state->status(), ['idle', 'generating', 'not_ready'], true);
        $needsIdleStart = ! $done && $state->status() === 'idle' && $plan->goal !== null && ! $state->finished();
        if ($needsDoneClose || $needsIdleStart) {
            $state = DB::transaction(function () use ($project, $done) {
                $plan = LearnerPlan::where('project_id', $project->id)->lockForUpdate()->firstOrFail();
                $state = QuizState::from($plan);
                if ($done) {
                    if ($plan->goal !== null && ! $state->finished() && $state->unansweredCount() === 0
                        && in_array($state->status(), ['idle', 'generating', 'not_ready'], true)) {
                        $state->setStatus('ready')->finish();
                        $plan->quiz = $state->toArray();
                        $plan->save();
                    }
                } elseif ($state->status() === 'idle' && $plan->goal !== null && ! $state->finished()) {
                    $this->orderBatch($state, $project);
                    $plan->quiz = $state->toArray();
                    $plan->save();
                }

                return $state;
            });
            $this->publish($project->id, $state);
        }

        return response()->json($state->publicView());
    }

    public function answer(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);
        $data = $request->validate([
            'item_id' => ['required', 'uuid'],
            'choice_index' => ['required', 'integer', 'between:0,3'],
        ]);
        LearnerPlan::firstOrCreate(['project_id' => $project->id]);

        // Атомарно: лише один з паралельних запитів відповість на поточне питання.
        [$correct, $quote, $state] = DB::transaction(function () use ($project, $data) {
            $plan = LearnerPlan::where('project_id', $project->id)->lockForUpdate()->firstOrFail();
            $state = QuizState::from($plan);
            $correct = $state->answer($data['item_id'], $data['choice_index']);
            if ($correct === null) {
                throw new KnowledgeException('no_question', 'Це питання вже не поточне', [], 409);
            }
            $quote = collect($state->items())->firstWhere('id', $data['item_id'])['quote'];
            $this->orderBatch($state, $project);
            // Книга вже оброблена й невідповідених питань не лишилося — завершуємо тест тими, що є.
            if ($project->book->status === 'done' && $state->unansweredCount() === 0 && ! $state->finished()) {
                $state->setStatus('ready')->finish();
            }
            $plan->quiz = $state->toArray();
            $plan->invalidateRoadmap();
            $plan->save();

            return [$correct, $quote, $state];
        });
        $this->publish($project->id, $state);

        return response()->json(['correct' => $correct, 'quote' => $quote, 'quiz' => $state->publicView()]);
    }

    public function more(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);
        LearnerPlan::firstOrCreate(['project_id' => $project->id]);

        $state = DB::transaction(function () use ($project) {
            $plan = LearnerPlan::where('project_id', $project->id)->lockForUpdate()->firstOrFail();
            $state = QuizState::from($plan);
            // Збій обробки книги остаточний; збій пакета питань (`failed` у тесті) повторюється як «Повторити».
            if ($project->book->status === 'failed') {
                throw new KnowledgeException('run_failed', 'Обробку книги перервано: нових питань не буде', [], 409);
            }
            if ($state->status() === 'failed') {
                $state->setStatus('ready');
            }
            $state->extend(self::MORE_STEP);
            $this->orderBatch($state, $project);
            $plan->quiz = $state->toArray();
            $plan->save();

            return $state;
        });
        $this->publish($project->id, $state);

        return response()->json($state->publicView());
    }

    public function finish(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);
        LearnerPlan::firstOrCreate(['project_id' => $project->id]);

        $state = DB::transaction(function () use ($project) {
            $plan = LearnerPlan::where('project_id', $project->id)->lockForUpdate()->firstOrFail();
            $state = QuizState::from($plan)->finish();
            $plan->quiz = $state->toArray();
            $plan->save();

            return $state;
        });
        $this->publish($project->id, $state);

        return response()->json($state->publicView());
    }

    /** Чи потрібен наступний пакет: так — статус «generating» (задача ставиться після транзакції). */
    private function orderBatch(QuizState $state, Project $project): void
    {
        $blocked = $state->finished() || in_array($state->status(), ['failed', 'unavailable'], true);
        // Додаткові питання — лише поки книга обробляється (ADR-0026).
        if (! $blocked && $state->needsBatch(processing: $project->book->status !== 'done')) {
            $state->setStatus('generating');
        }
    }

    private function publish(string $projectId, QuizState $state): void
    {
        QuizUpdated::dispatch($projectId, $state->publicView());
        if ($state->status() === 'generating') {
            GenerateQuizBatch::dispatch($projectId);
        }
    }
}

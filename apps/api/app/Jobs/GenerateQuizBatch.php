<?php

namespace App\Jobs;

use App\Events\QuizUpdated;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use App\Learner\QuizState;
use App\Models\LearnerPlan;
use Illuminate\Bus\Queueable;
use Illuminate\Contracts\Queue\ShouldBeUniqueUntilProcessing;
use Illuminate\Contracts\Queue\ShouldQueue;
use Illuminate\Foundation\Bus\Dispatchable;
use Illuminate\Queue\InteractsWithQueue;
use Illuminate\Support\Facades\DB;

/**
 * Замовляє в Python пакет питань тесту рівня й дописує його в план учня.
 *
 * Унікальність лише до початку обробки: задача може сама поставити наступну.
 * Під час виклику Python рядок плану не блокується — учень відповідає й змінює ціль,
 * тож результат записується окремою короткою транзакцією з `lockForUpdate`.
 */
class GenerateQuizBatch implements ShouldBeUniqueUntilProcessing, ShouldQueue
{
    use Dispatchable, InteractsWithQueue, Queueable;

    // Без фіксованих спроб: not_ready (дерево ще будується) повторюється до дедлайну retryUntil().
    // Таймаут менший за retry_after черги (180 с) і більший за HTTP-таймаут LLM (90 с).
    public int $timeout = 150;

    // Загублена задача не блокує проєкт довше за цей час.
    public int $uniqueFor = 600;

    public function __construct(public string $projectId)
    {
        $this->onQueue('quiz');
    }

    public function retryUntil(): \DateTimeInterface
    {
        return now()->addHours(3);
    }

    public function uniqueId(): string
    {
        return $this->projectId;
    }

    public function handle(KnowledgeClient $knowledge): void
    {
        $plan = LearnerPlan::with('project.book')->where('project_id', $this->projectId)->first();
        if ($plan === null || $plan->project?->book === null || $plan->goal === null || $plan->goal === '') {
            return;
        }
        $state = QuizState::from($plan);
        // Питання добираються лише поки книга обробляється; після `done` закінчуємо тими, що вже є.
        $processing = $plan->project->book->status !== 'done';
        if (! $processing) {
            if (! $state->finished() && in_array($state->status(), ['generating', 'not_ready'], true)) {
                $this->update($plan->goal, function (QuizState $s) {
                    if ($s->unansweredCount() === 0) {
                        $s->finish();
                    }

                    return $s->setStatus('ready');
                });
            }

            return;
        }
        if ($state->finished() || ! $state->needsBatch(processing: $processing)) {
            return;
        }

        $goal = $plan->goal;
        try {
            $out = $knowledge->quizBatch($plan->project->book->run_id, [
                'goal' => $goal,
                'purpose' => $plan->purpose,
                'history' => $state->history(),
                // Python не знає невідповіданих питань, тож може їх повторити: просимо із запасом
                // на такі дублі, а дописуємо не більше room().
                'size' => max(1, min(QuizState::BATCH_SIZE, $state->room($processing) + $state->unansweredCount())),
                'first' => $state->budget() === null,
            ]);
        } catch (KnowledgeException $e) {
            // quiz_unavailable (422) — книга не годиться для тесту; run_failed (409) і решта — збій.
            $this->update($goal, fn (QuizState $s) => $e->errorCode === 'quiz_unavailable'
                ? $s->setStatus('unavailable')->finish()
                : $s->setStatus('failed'));

            return;
        }

        if (($out['status'] ?? null) === 'not_ready') {
            // Дерево розділів ще будується: повторюємо пізніше, SPA показує «Добираю питання…».
            if ($this->update($goal, fn (QuizState $s) => $s->setStatus('not_ready'))) {
                $this->release(max(1, (int) ($out['retry_after'] ?? 5)));
            }

            return;
        }

        $again = false;
        $this->update($goal, function (QuizState $s) use ($out, &$again, $processing) {
            // Інша задача могла дописати пакет, поки ми чекали Python.
            if (! $s->needsBatch(processing: $processing)) {
                return $s;
            }
            $added = $s->append((array) ($out['questions'] ?? []), $s->budget() === null ? null : $s->room($processing));
            if (isset($out['budget'])) {
                $s->setBudget((int) $out['budget']);
            }
            if (isset($out['required'])) {
                $s->setRequired((int) $out['required']);
            }
            // Пакет без нових питань. Якщо невідповідані ще є — це лише дублі їх, тест триває
            // (наступна відповідь замовить пакет знову). Якщо ж запасу нема — Python більше нічого
            // не дасть, тест завершуємо, щоб учень пішов далі.
            if ($added === 0) {
                if ($s->unansweredCount() === 0) {
                    $s->finish();
                }

                return $s->setStatus('ready');
            }
            // Python відсіяв частину питань або учень устиг відповісти, поки ми чекали: запас ще
            // малий — одразу наступний пакет, не чекаючи відповіді.
            $again = $s->needsBatch(processing: $processing);

            return $s->setStatus($again ? 'generating' : 'ready');
        });
        if ($again) {
            self::dispatch($this->projectId);
        }
    }

    /** Дедлайн retryUntil() сплив або виняток: тест у стані збою. */
    public function failed(\Throwable $e): void
    {
        $plan = LearnerPlan::where('project_id', $this->projectId)->first();
        if ($plan !== null) {
            $this->update((string) $plan->goal, fn (QuizState $s) => $s->setStatus('failed'));
        }
    }

    /**
     * Читання-зміна-запис стану під блокуванням. Пакет, замовлений під іншу ціль, відкидається.
     *
     * @param  callable(QuizState): QuizState  $change
     */
    private function update(string $goal, callable $change): bool
    {
        $view = DB::transaction(function () use ($goal, $change) {
            $plan = LearnerPlan::where('project_id', $this->projectId)->lockForUpdate()->first();
            if ($plan === null || $plan->goal !== $goal) {
                return null;
            }
            $state = $change(QuizState::from($plan));
            $plan->quiz = $state->toArray();
            $plan->save();

            return $state->publicView();
        });

        if ($view === null) {
            return false;
        }
        QuizUpdated::dispatch($this->projectId, $view);

        return true;
    }
}

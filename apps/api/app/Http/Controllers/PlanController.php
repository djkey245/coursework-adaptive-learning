<?php

namespace App\Http\Controllers;

use App\Events\QuizUpdated;
use App\Http\Controllers\Concerns\ResolvesLearnerPlan;
use App\Jobs\GenerateQuizBatch;
use App\Knowledge\KnowledgeClient;
use App\Learner\PlanPayload;
use App\Learner\QuizState;
use App\Models\LearnerPlan;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\DB;

/** План учня: ціль, темп, дедлайн; ціль перетворюється на targets через Python. */
class PlanController extends Controller
{
    use ResolvesLearnerPlan;

    public function __construct(private readonly KnowledgeClient $knowledge) {}

    public function show(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);

        return response()->json(PlanPayload::view($this->planOf($project)));
    }

    public function update(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);
        $data = $request->validate([
            'goal' => ['sometimes', 'string', 'min:1', 'max:2000'],
            'purpose' => ['sometimes', 'nullable', 'in:exam,work,interest,other'],
            'hours_per_week' => ['sometimes', 'numeric', 'gt:0', 'max:168'],
            'deadline' => ['sometimes', 'nullable', 'date_format:Y-m-d'],
            'self_level' => ['sometimes', 'nullable', 'in:novice,some,confident'],
            'known_sections' => ['sometimes', 'array', 'max:200'],
            'known_sections.*' => ['string', 'max:200'],
        ]);
        $plan = $this->planOf($project);

        // Платний виклик лише коли ціль змінилась або збережена ціль ще чекає уточнення
        // (ті самі слова після зміни правил відбору цілей мають перерахуватись, ADR-0020).
        $goalTextChanged = isset($data['goal']) && $data['goal'] !== $plan->goal;
        $goalChanged = $goalTextChanged || (isset($data['goal']) && $plan->needs_clarification);
        $targets = null;
        if ($goalChanged && $project->book->status === 'done') {
            // Виклик Python — поза транзакцією: рядок плану не тримається на час LLM.
            $targets = $this->knowledge->targets($project->book->run_id, ['goal' => $data['goal']]);
        }

        // Тест рівня оновлюється з боку черги, тож зміна — під блокуванням рядка.
        $quizView = null;
        $plan = DB::transaction(function () use ($plan, $data, $goalChanged, $goalTextChanged, $targets, &$quizView) {
            $plan = LearnerPlan::lockForUpdate()->findOrFail($plan->id);
            if ($goalChanged) {
                if ($targets !== null) {
                    $plan->targets = array_values($targets['targets'] ?? []);
                    $plan->needs_clarification = (bool) ($targets['needs_clarification'] ?? false);
                    $plan->targets_stale = false;
                } else {
                    // Книга ще обробляється: targets обчисляться при першому роадмапі.
                    $plan->targets_stale = true;
                }
                $plan->invalidateRoadmap();
            }
            if ($goalTextChanged) {
                // Відповіді лишаються свідченнями про учня; невідповідені питання були під стару ціль.
                $quiz = QuizState::from($plan)->dropUnanswered();
                if (! $quiz->finished()) {
                    $processing = $plan->project->book->status !== 'done';
                    if (! $processing) {
                        $quiz->setStatus('ready')->finish();
                    } else {
                        $quiz->setStatus($quiz->needsBatch(processing: true) ? 'generating' : 'ready');
                        $quizView = $quiz->publicView();
                    }
                }
                $plan->quiz = $quiz->toArray();
            }

            // Зміна темпу, дедлайну, самооцінки чи відомих розділів вловлюється хешем роадмапу.
            $plan->fill($data);
            $plan->save();

            return $plan;
        });

        if ($quizView !== null) {
            QuizUpdated::dispatch($project->id, $quizView);
            if ($quizView['status'] === 'generating') {
                GenerateQuizBatch::dispatch($project->id);
            }
        }

        return response()->json(PlanPayload::view($plan->refresh()));
    }

    /** Розділи першого рівня зі змісту книги для картки «Що вже знаєте?»; доступні ще під час обробки. */
    public function chapters(Request $request, string $id): JsonResponse
    {
        $project = $this->find($request, $id);

        return response()->json($this->knowledge->chapters($project->book->run_id));
    }
}

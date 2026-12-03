<?php

namespace App\Http\Controllers;

use App\Http\Controllers\Concerns\ResolvesLearnerPlan;
use App\Knowledge\KnowledgeClient;
use App\Knowledge\KnowledgeException;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Str;

/**
 * «Перевірити себе» за однією темою: 5 питань від Python, відповіді оцінює Laravel,
 * `correct_index` назовні не виходить. Висновок лише показується — роадмап не змінюється,
 * рішення («Я це вже знаю») ухвалює учень. Стан перевірки живе в кеші добу.
 */
class TopicCheckController extends Controller
{
    use ResolvesLearnerPlan;

    public const SIZE = 5;

    private const TTL_SECONDS = 86400;

    public function __construct(private readonly KnowledgeClient $knowledge) {}

    public function start(Request $request, string $id, string $sphere): JsonResponse
    {
        $project = $this->readyProject($request, $id);
        $out = $this->knowledge->topicQuiz($project->book->run_id, $sphere, ['size' => self::SIZE]);

        $check = [
            'id' => (string) Str::uuid(),
            'project_id' => $project->id,
            'sphere_id' => $sphere,
            'items' => array_map(fn (array $q) => [
                'id' => $q['id'], 'stem' => $q['stem'], 'options' => array_values($q['options']),
                'correct_index' => $q['correct_index'], 'quote' => $q['quote'],
                'page_start' => $q['page_start'], 'page_end' => $q['page_end'],
                'choice' => null, 'correct' => null,
            ], (array) ($out['questions'] ?? [])),
        ];
        Cache::put($this->key($check['id']), $check, self::TTL_SECONDS);

        return response()->json($this->view($check));
    }

    public function answer(Request $request, string $id, string $check): JsonResponse
    {
        $project = $this->find($request, $id);
        $data = $request->validate([
            'item_id' => ['required', 'string'],
            'choice_index' => ['required', 'integer', 'between:0,3'],
        ]);

        // Атомарно: дві вкладки не запишуть різні відповіді на одне питання.
        return Cache::lock($this->key($check).':lock', 10)->block(5, function () use ($project, $check, $data) {
            $state = Cache::get($this->key($check));
            if (! is_array($state) || $state['project_id'] !== $project->id) {
                throw new KnowledgeException('check_not_found', 'Перевірку не знайдено або вона застаріла', [], 404);
            }
            $index = collect($state['items'])->search(fn ($i) => $i['id'] === $data['item_id']);
            if ($index === false || $state['items'][$index]['choice'] !== null) {
                throw new KnowledgeException('no_question', 'На це питання вже відповіли', [], 409);
            }
            $item = &$state['items'][$index];
            $item['choice'] = $data['choice_index'];
            $item['correct'] = $data['choice_index'] === $item['correct_index'];
            $result = ['correct' => $item['correct'], 'quote' => $item['quote'],
                'page_start' => $item['page_start'], 'page_end' => $item['page_end']];
            unset($item);
            Cache::put($this->key($check), $state, self::TTL_SECONDS);

            return response()->json($result + ['check' => $this->view($state)]);
        });
    }

    /** Висновок за часткою правильних: ≥ 80 % — знаєте, ≥ 60 % — варто повторити, інакше — слабке місце. */
    public static function verdict(int $correct, int $total): string
    {
        if ($total === 0) {
            return 'focus';
        }
        $share = $correct / $total;

        return $share >= 0.8 ? 'known' : ($share >= 0.6 ? 'review' : 'focus');
    }

    /**
     * Вигляд для SPA: без `correct_index`; підсумок — коли відповіли на все.
     *
     * @param  array<string, mixed>  $state
     * @return array<string, mixed>
     */
    private function view(array $state): array
    {
        $items = $state['items'];
        $answered = array_filter($items, fn ($i) => $i['choice'] !== null);
        $correct = count(array_filter($answered, fn ($i) => $i['correct']));
        $done = count($answered) === count($items);

        return [
            'id' => $state['id'],
            'sphere_id' => $state['sphere_id'],
            'questions' => array_map(fn ($i) => [
                'id' => $i['id'], 'stem' => $i['stem'], 'options' => $i['options'], 'choice' => $i['choice'],
                'correct' => $i['correct'],
            ], $items),
            'result' => $done ? [
                'correct' => $correct, 'total' => count($items), 'verdict' => self::verdict($correct, count($items)),
            ] : null,
        ];
    }

    private function key(string $checkId): string
    {
        return "topic-check:{$checkId}";
    }
}

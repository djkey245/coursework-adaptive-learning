<?php

use App\Models\LearnerPlan;
use App\Models\Project;
use App\Models\User;
use Illuminate\Support\Str;

const LS1 = '33333333-3333-4333-8333-333333333333';
const LS2 = '55555555-5555-4555-8555-555555555555';

/** Проєкт із готовою книгою; $plan — атрибути плану (null — без рядка плану). */
function learnerProject(User $user, ?array $plan = ['goal' => 'Вивчити граф'], string $status = 'done'): Project
{
    $project = Project::create(['user_id' => $user->id, 'title' => 'Книга']);
    $project->book()->create([
        'run_id' => (string) Str::uuid(),
        'book_id' => (string) Str::uuid(),
        'position' => 0,
        'profile' => 'default',
        'estimate' => ['total_usd' => 1],
        'status' => $status,
        'progress' => ['status' => $status, 'seq' => 5],
        'progress_seq' => 5,
        'progress_at' => now(),
    ]);
    if ($plan !== null) {
        // Без явного `quiz` тест рівня вважається завершеним, щоб не заважати іншим маршрутам.
        if (! array_key_exists('quiz', $plan)) {
            $plan['quiz'] = quizState([], ['finished' => true]);
        }
        LearnerPlan::create(['project_id' => $project->id] + $plan);
    }

    return $project;
}

/** Питання тесту рівня в сховищі плану (з `correct_index` і `anchor`). @return array<string, mixed> */
function quizItem(array $over = []): array
{
    return $over + [
        'id' => (string) Str::uuid(),
        'anchor' => 'toc:v1:2:abcd1234',
        'section' => 'Розділ 2',
        'stem' => 'Питання?',
        'options' => ['a', 'b', 'c', 'd'],
        'correct_index' => 2,
        'quote' => 'цитата',
        'batch' => 1,
        'choice' => null,
        'correct' => null,
    ];
}

/** Стан тесту в `learner_plans.quiz`. @param  array<int, array<string, mixed>>  $items */
function quizState(array $items, array $over = []): array
{
    return $over + ['status' => 'ready', 'budget' => 8, 'extended' => 0, 'finished' => false, 'items' => $items];
}

/** Питання так, як його віддає Python (без полів відповіді учня). @return array<string, mixed> */
function pyQuestion(int $n = 1): array
{
    return [
        'id' => (string) Str::uuid(),
        'anchor' => "toc:v1:{$n}:abcd123{$n}",
        'section' => "Розділ {$n}",
        'stem' => "Питання {$n}?",
        'options' => ['a', 'b', 'c', 'd'],
        'correct_index' => 1,
        'quote' => 'цитата',
    ];
}

/** Чи зустрічається ключ на будь-якій глибині. */
function hasKeyDeep(mixed $data, string $key): bool
{
    if (! is_array($data)) {
        return false;
    }
    foreach ($data as $k => $v) {
        if ($k === $key || hasKeyDeep($v, $key)) {
            return true;
        }
    }

    return false;
}

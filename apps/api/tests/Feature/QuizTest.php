<?php

use App\Events\QuizUpdated;
use App\Jobs\GenerateQuizBatch;
use App\Knowledge\KnowledgeClient;
use App\Models\LearnerPlan;
use App\Models\User;
use Illuminate\Contracts\Queue\Job;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Event;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Illuminate\Support\Str;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    Queue::fake();
    Event::fake([QuizUpdated::class]);
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

function runQuizJob(string $projectId, ?Job $queueJob = null): void
{
    $job = new GenerateQuizBatch($projectId);
    if ($queueJob !== null) {
        $job->setJob($queueJob);
    }
    $job->handle(app(KnowledgeClient::class));
}

function quizOf(string $projectId): ?array
{
    return LearnerPlan::where('project_id', $projectId)->firstOrFail()->quiz;
}

/** N питань одного пакету; перші $answered вже мають відповідь. */
function quizBatchItems(int $n, int $answered = 0, int $batch = 1): array
{
    return array_map(fn ($i) => quizItem([
        'batch' => $batch,
        'anchor' => "toc:v1:{$i}:abcd123{$i}",
        'choice' => $i <= $answered ? 2 : null,
        'correct' => $i <= $answered ? true : null,
    ]), range(1, $n));
}

it('goal_during_processing_dispatches_batch_without_targets', function () {
    Http::fake();
    $p = learnerProject($this->user, ['goal' => 'Стара', 'quiz' => null], 'running');

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Нова'])
        ->assertOk()
        ->assertJsonPath('quiz.status', 'generating');

    Http::assertNothingSent();
    expect(LearnerPlan::first()->targets_stale)->toBeTrue();
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
    Event::assertDispatched(QuizUpdated::class);
});

it('job_appends_questions_and_broadcasts', function () {
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'budget' => 8, 'questions' => array_map('pyQuestion', [1, 2, 3, 4])])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'purpose' => 'exam', 'quiz' => null], 'running');

    runQuizJob($p->id);

    Http::assertSent(fn ($r) => $r['first'] === true && $r['goal'] === 'Граф' && $r['purpose'] === 'exam'
        && $r['size'] === 3 && $r['history'] === []);
    $quiz = quizOf($p->id);
    expect($quiz['status'])->toBe('ready')->and($quiz['budget'])->toBe(8)->and($quiz['items'])->toHaveCount(4)
        ->and($quiz['items'][0]['choice'])->toBeNull();
    Event::assertDispatched(QuizUpdated::class, fn ($e) => $e->projectId === $p->id && $e->view['status'] === 'ready');
    // Чотири невідповідені — запасу досить, наступний пакет ще не потрібен.
    Queue::assertNothingPushed();
});

it('job_second_batch_sends_history_and_drops_repeated_anchors', function () {
    $items = quizBatchItems(4, 3);
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => [
        pyQuestion(4), // якір 4 уже є серед питань (невідповіджене)
        pyQuestion(5), pyQuestion(6),
    ]])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    runQuizJob($p->id);

    Http::assertSent(fn ($r) => $r['first'] === false && count($r['history']) === 3
        && array_keys($r['history'][0]) === ['anchor', 'stem', 'correct'] && $r['history'][0]['correct'] === true);
    $quiz = quizOf($p->id);
    expect($quiz['items'])->toHaveCount(6)->and($quiz['budget'])->toBe(8)
        ->and(array_column($quiz['items'], 'batch'))->toBe([1, 1, 1, 1, 2, 2]);
});

it('job_accepts_repeat_of_answered_section', function () {
    $items = quizBatchItems(4, 4);
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => [pyQuestion(1), pyQuestion(2)]])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    runQuizJob($p->id);

    $quiz = quizOf($p->id);
    expect($quiz['items'])->toHaveCount(6)->and($quiz['finished'])->toBeFalse()->and($quiz['status'])->toBe('generating');
    // У запасі лише 2 питання: задача одразу замовляє наступний пакет, не чекаючи відповіді.
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
});

it('job_size_limited_by_budget_room', function () {
    $items = quizBatchItems(6, 5);
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => [pyQuestion(7)]])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['budget' => 7])], 'running');

    runQuizJob($p->id);

    // room 1 + 1 відкрите: запас на дубль, дописується не більше room.
    Http::assertSent(fn ($r) => $r['size'] === 2);
    $quiz = quizOf($p->id);
    expect($quiz['items'])->toHaveCount(7)->and($quiz['status'])->toBe('ready');
    Queue::assertNothingPushed();
});

it('job_dupes_of_open_questions_do_not_finish_quiz', function () {
    $items = quizBatchItems(4, 3);
    // Єдине питання повторює невідповідене (якір 4): учень ще має що відповідати.
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => [pyQuestion(4)]])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    runQuizJob($p->id);

    $quiz = quizOf($p->id);
    expect($quiz['finished'])->toBeFalse()->and($quiz['status'])->toBe('ready')->and($quiz['items'])->toHaveCount(4);
});

it('job_empty_batch_without_open_questions_finishes_quiz', function () {
    $items = quizBatchItems(4, 4);
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => []])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    runQuizJob($p->id);

    $quiz = quizOf($p->id);
    expect($quiz['finished'])->toBeTrue()->and($quiz['status'])->toBe('ready');
    Event::assertDispatched(QuizUpdated::class, fn ($e) => $e->view['finished'] === true);
});

it('processing_dupe_batch_keeps_quiz_open_and_caps_by_room', function () {
    // 4 питання, 2 відповіді, книга в обробці — room 2; Python повторив відкрите питання.
    $items = quizBatchItems(4, 2);
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'ok', 'questions' => [pyQuestion(3), pyQuestion(9)]])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['budget' => 6, 'required' => 5])], 'running');

    runQuizJob($p->id);

    // Запит із запасом на дублі (room 2 + 2 відкритих), дописано унікальне питання.
    Http::assertSent(fn ($r) => $r['size'] === 3);
    $quiz = quizOf($p->id);
    expect($quiz['finished'])->toBeFalse()->and($quiz['items'])->toHaveCount(5)
        ->and($quiz['items'][4]['anchor'])->toBe(pyQuestion(9)['anchor']);
});

it('done_book_job_closes_generating_quiz_without_calling_python', function () {
    Http::fake();
    $items = quizBatchItems(3, 3);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['status' => 'generating', 'budget' => 12, 'required' => 5])], 'done');

    runQuizJob($p->id);

    Http::assertNothingSent();
    $quiz = quizOf($p->id);
    expect($quiz['status'])->toBe('ready')->and($quiz['finished'])->toBeTrue();
    Event::assertDispatched(QuizUpdated::class, fn ($e) => $e->view['finished'] === true);
});

it('job_many_not_ready_releases_do_not_fail_quiz', function () {
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'not_ready', 'retry_after' => 15])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');
    $queueJob = Mockery::mock(Job::class);
    $queueJob->shouldReceive('release')->times(40)->with(15);

    foreach (range(1, 40) as $_) {
        runQuizJob($p->id, $queueJob);
    }

    expect(quizOf($p->id)['status'])->toBe('not_ready');
    $job = new GenerateQuizBatch($p->id);
    expect($job->tries ?? null)->toBeNull()
        ->and($job->retryUntil()->getTimestamp())->toBeGreaterThan(now()->addHours(2)->getTimestamp())
        ->and($job->uniqueFor)->toBe(600);
});

it('job_not_ready_releases', function () {
    Http::fake(['*/quiz/batch' => Http::response(['status' => 'not_ready', 'retry_after' => 7])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');
    $queueJob = Mockery::mock(Job::class);
    $queueJob->shouldReceive('release')->once()->with(7);

    runQuizJob($p->id, $queueJob);

    expect(quizOf($p->id)['status'])->toBe('not_ready');
    Event::assertDispatched(QuizUpdated::class, fn ($e) => $e->view['status'] === 'not_ready');
});

it('job_unavailable_finishes_quiz', function () {
    Http::fake(['*/quiz/batch' => Http::response(['code' => 'quiz_unavailable', 'message' => 'x'], 422)]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');

    runQuizJob($p->id);

    $quiz = quizOf($p->id);
    expect($quiz['status'])->toBe('unavailable')->and($quiz['finished'])->toBeTrue();
});

it('job_failed_run_sets_failed', function () {
    Http::fake(['*/quiz/batch' => Http::response(['code' => 'run_failed', 'message' => 'x'], 409)]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');

    runQuizJob($p->id);

    expect(quizOf($p->id)['status'])->toBe('failed');
    Event::assertDispatched(QuizUpdated::class, fn ($e) => $e->view['status'] === 'failed');
});

it('job_other_error_sets_failed', function () {
    Http::fake(['*/quiz/batch' => Http::response('boom', 500)]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');

    runQuizJob($p->id);

    expect(quizOf($p->id)['status'])->toBe('failed');
});

it('job_drops_batch_when_goal_changed_during_call', function () {
    $p = learnerProject($this->user, ['goal' => 'Стара', 'quiz' => null], 'running');
    Http::fake(function () use ($p) {
        // Учень змінює ціль, поки Python складає пакет.
        LearnerPlan::where('project_id', $p->id)->update(['goal' => 'Нова']);

        return Http::response(['status' => 'ok', 'budget' => 8, 'questions' => [pyQuestion(1)]]);
    });

    runQuizJob($p->id);

    expect(quizOf($p->id))->toBeNull();
    Event::assertNotDispatched(QuizUpdated::class);
});

it('job_keeps_answer_made_during_call', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState(quizBatchItems(4, 3))], 'running');
    Http::fake(function () use ($p) {
        // Учень відповів на 4-те питання, поки Python складає пакет.
        $plan = LearnerPlan::where('project_id', $p->id)->first();
        $quiz = $plan->quiz;
        $quiz['items'][3]['choice'] = 0;
        $quiz['items'][3]['correct'] = false;
        $plan->update(['quiz' => $quiz]);

        return Http::response(['status' => 'ok', 'questions' => [pyQuestion(5)]]);
    });

    runQuizJob($p->id);

    $items = quizOf($p->id)['items'];
    expect($items)->toHaveCount(5)->and($items[3]['choice'])->toBe(0);
});

it('public_view_hides_correct_index_and_anchor', function () {
    $items = [...quizBatchItems(2, 1)];
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    $r = $this->getJson("/api/v1/projects/{$p->id}/quiz")->assertOk();

    expect(hasKeyDeep($r->json(), 'correct_index'))->toBeFalse()
        ->and(hasKeyDeep($r->json(), 'anchor'))->toBeFalse()
        ->and($r->json('answered.0.quote'))->toBe('цитата')
        ->and($r->json('current.stem'))->toBe('Питання?')
        ->and($r->json('current'))->not->toHaveKey('quote')
        ->and($r->json('remaining_in_budget'))->toBe(7);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['hours_per_week' => 3])->assertOk()
        ->assertJsonPath('quiz.status', 'ready');
});

it('quiz_works_for_owner_only_while_book_is_processing', function () {
    $own = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState([])], 'running');
    $foreign = learnerProject(User::factory()->create(), ['goal' => 'Граф', 'quiz' => quizState([])], 'running');

    $this->getJson("/api/v1/projects/{$own->id}/quiz")->assertOk();
    $this->getJson("/api/v1/projects/{$foreign->id}/quiz")->assertNotFound();
});

it('answer_grades_and_prefetches_when_ahead_runs_low', function () {
    $items = quizBatchItems(4);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    $r = $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[0]['id'], 'choice_index' => 2])
        ->assertOk()->assertJsonPath('correct', true)->assertJsonPath('quote', 'цитата');
    expect(hasKeyDeep($r->json(), 'correct_index'))->toBeFalse();
    // У запасі ще 3 питання — пакет не потрібен.
    Queue::assertNothingPushed();

    // Лишилось 2: наступний пакет замовляється, поки учень відповідає на них.
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[1]['id'], 'choice_index' => 0])
        ->assertOk()->assertJsonPath('correct', false)
        ->assertJsonPath('quiz.status', 'generating')->assertJsonPath('quiz.current.id', $items[2]['id']);
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
    Queue::assertPushed(GenerateQuizBatch::class, 1);
});

it('answer_same_item_twice_409', function () {
    $items = quizBatchItems(4);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');
    $body = ['item_id' => $items[0]['id'], 'choice_index' => 2];

    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", $body)->assertOk();
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", $body)->assertStatus(409)->assertJsonPath('code', 'no_question');
    expect(array_column(quizOf($p->id)['items'], 'choice'))->toBe([2, null, null, null]);
});

it('answer_stale_item_409', function () {
    $items = quizBatchItems(4);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items)], 'running');

    // Не поточне питання (третє) і зовсім чужий id.
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[2]['id'], 'choice_index' => 2])
        ->assertStatus(409)->assertJsonPath('code', 'no_question');
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => (string) Str::uuid(), 'choice_index' => 2])
        ->assertStatus(409)->assertJsonPath('code', 'no_question');
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => 'x', 'choice_index' => 7])->assertStatus(422);
});

it('goal_change_keeps_answered_drops_unanswered', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [LS1], 'probs' => [], 'needs_clarification' => false])]);
    $p = learnerProject($this->user, ['goal' => 'Стара', 'quiz' => quizState(quizBatchItems(4, 2))], 'running');

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Нова'])->assertOk();

    $plan = LearnerPlan::first();
    expect($plan->quiz['items'])->toHaveCount(2)->and($plan->quiz['status'])->toBe('generating')
        ->and($plan->targets_stale)->toBeTrue();
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
});

it('goal_change_on_done_book_finishes_quiz_without_new_batch', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [LS1], 'probs' => [], 'needs_clarification' => false])]);
    $p = learnerProject($this->user, ['goal' => 'Стара', 'quiz' => quizState(quizBatchItems(4, 2))], 'done');

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Нова'])->assertOk();

    $plan = LearnerPlan::first();
    expect($plan->quiz['items'])->toHaveCount(2)
        ->and($plan->quiz['status'])->toBe('ready')
        ->and($plan->quiz['finished'])->toBeTrue()
        ->and($plan->targets_stale)->toBeFalse()->and($plan->targets)->toBe([LS1]);
    Queue::assertNothingPushed();
});

it('more_on_failed_run_409_and_answers_kept', function () {
    $items = quizBatchItems(4, 1);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['status' => 'failed'])], 'failed');

    $this->postJson("/api/v1/projects/{$p->id}/quiz/more")->assertStatus(409)->assertJsonPath('code', 'run_failed');
    // Учень дограє завантажені питання; нових пакетів не замовляємо.
    foreach ([1, 2, 3] as $i) {
        $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[$i]['id'], 'choice_index' => 2])->assertOk();
    }
    Queue::assertNothingPushed();
    $quiz = quizOf($p->id);
    expect($quiz['status'])->toBe('failed')->and($quiz['extended'])->toBe(0)
        ->and(array_filter(array_column($quiz['items'], 'choice'), fn ($c) => $c !== null))->toHaveCount(4);
});

it('more_on_failed_batch_with_live_run_retries_generation', function () {
    $items = quizBatchItems(4, 4);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['status' => 'failed', 'budget' => 4])], 'running');

    $this->postJson("/api/v1/projects/{$p->id}/quiz/more")
        ->assertOk()
        ->assertJsonPath('status', 'generating');

    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
    expect(quizOf($p->id)['status'])->toBe('generating');
});

it('show_idle_with_goal_orders_generation', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'running');

    $this->getJson("/api/v1/projects/{$p->id}/quiz")
        ->assertOk()
        ->assertJsonPath('status', 'generating');

    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
    expect(quizOf($p->id)['status'])->toBe('generating');
    Event::assertDispatched(QuizUpdated::class);

    // Повторний GET не ставить задачу вдруге.
    $this->getJson("/api/v1/projects/{$p->id}/quiz")->assertOk();
    Queue::assertPushed(GenerateQuizBatch::class, 1);
});

it('show_idle_on_done_book_finishes_without_generation', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => null], 'done');

    $this->getJson("/api/v1/projects/{$p->id}/quiz")
        ->assertOk()
        ->assertJsonPath('status', 'ready')
        ->assertJsonPath('finished', true);

    Queue::assertNothingPushed();
});

it('show_idle_without_goal_or_finished_does_nothing', function () {
    $p = learnerProject($this->user, ['goal' => null, 'quiz' => null], 'done');
    $this->getJson("/api/v1/projects/{$p->id}/quiz")->assertOk()->assertJsonPath('status', 'idle');
    Queue::assertNothingPushed();
});

it('budget_reached_no_prefetch_until_more', function () {
    $items = quizBatchItems(4);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState($items, ['budget' => 4])], 'running');

    foreach ($items as $it) {
        $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $it['id'], 'choice_index' => 2])->assertOk();
    }
    Queue::assertNothingPushed();

    $this->postJson("/api/v1/projects/{$p->id}/quiz/more")->assertOk()
        ->assertJsonPath('extended', 4)->assertJsonPath('status', 'generating')->assertJsonPath('remaining_in_budget', 4);
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
});

it('finish_marks_finished', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState(quizBatchItems(4, 2))], 'running');

    $this->postJson("/api/v1/projects/{$p->id}/quiz/finish")->assertOk()->assertJsonPath('finished', true);

    expect(quizOf($p->id)['finished'])->toBeTrue();
    Queue::assertNothingPushed();
});

it('done_book_stops_prefetch_at_required_questions', function () {
    // 5 обов'язкових із 12: книгу оброблено — нових питань понад 5 не замовляємо (ADR-0026).
    $items = quizBatchItems(5);
    $state = quizState($items, ['budget' => 12, 'required' => 5]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => $state], 'done');

    foreach (array_slice($items, 0, 4) as $it) {
        $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $it['id'], 'choice_index' => 2])
            ->assertOk()->assertJsonPath('quiz.required', 5);
    }
    Queue::assertNothingPushed();
});

it('processing_book_prefetches_extra_questions_up_to_budget', function () {
    $items = quizBatchItems(5);
    $state = quizState($items, ['budget' => 12, 'required' => 5]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => $state], 'running');

    foreach (array_slice($items, 0, 3) as $it) {
        $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $it['id'], 'choice_index' => 2])->assertOk();
    }
    // Лишилось 2 в запасі, книга ще обробляється — додатковий пакет замовлено.
    Queue::assertPushedOn('quiz', GenerateQuizBatch::class);
});

it('done_book_does_not_generate_more_questions_and_finishes_on_last', function () {
    $items = quizBatchItems(3);
    $state = quizState($items, ['budget' => 12, 'required' => 5]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => $state], 'done');

    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[0]['id'], 'choice_index' => 2])
        ->assertOk()->assertJsonPath('quiz.status', 'ready')->assertJsonPath('quiz.finished', false);
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[1]['id'], 'choice_index' => 2])
        ->assertOk()->assertJsonPath('quiz.finished', false);
    $this->postJson("/api/v1/projects/{$p->id}/quiz/answer", ['item_id' => $items[2]['id'], 'choice_index' => 2])
        ->assertOk()->assertJsonPath('quiz.finished', true);
    Queue::assertNothingPushed();
});

it('job_stores_required_from_first_batch', function () {
    Http::fake(['*/quiz/batch' => Http::response([
        'status' => 'ok', 'budget' => 12, 'required' => 5, 'questions' => [pyQuestion()],
    ])]);
    $p = learnerProject($this->user, ['goal' => 'Граф', 'quiz' => quizState([], ['status' => 'generating', 'budget' => null])], 'running');

    runQuizJob($p->id);

    expect(quizOf($p->id))->toMatchArray(['budget' => 12, 'required' => 5]);
});

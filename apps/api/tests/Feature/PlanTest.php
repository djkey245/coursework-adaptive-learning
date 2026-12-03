<?php

use App\Learner\PlanPayload;
use App\Models\LearnerPlan;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Queue;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    Queue::fake();
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

it('plan_put_goal_calls_targets_once', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [LS1], 'probs' => [LS1 => 0.9], 'needs_clarification' => false])]);
    $p = learnerProject($this->user, null);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Освоїти графи', 'hours_per_week' => 3])
        ->assertOk()
        ->assertJsonPath('goal', 'Освоїти графи')
        ->assertJsonPath('targets', [LS1])
        ->assertJsonPath('needs_clarification', false);
    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Освоїти графи', 'hours_per_week' => 4])->assertOk();

    Http::assertSentCount(1);
    expect(LearnerPlan::first()->hours_per_week)->toBe(4.0);
});

it('plan_put_goal_change_resets_roadmap', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [LS2], 'probs' => [], 'needs_clarification' => true])]);
    $p = learnerProject($this->user, ['goal' => 'Стара', 'roadmap' => ['stages' => []], 'roadmap_hash' => 'x']);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Нова'])->assertOk()
        ->assertJsonPath('needs_clarification', true);

    $plan = LearnerPlan::first();
    expect($plan->roadmap)->toBeNull()->and($plan->roadmap_hash)->toBeNull()->and($plan->hours_per_week)->toBe(5.0);
});

it('plan_put_same_goal_retries_targets_when_unclear', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [LS1], 'probs' => [LS1 => 0.9], 'needs_clarification' => false])]);
    $p = learnerProject($this->user, ['goal' => 'Уся книга', 'needs_clarification' => true]);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Уся книга'])->assertOk()
        ->assertJsonPath('needs_clarification', false)
        ->assertJsonPath('targets', [LS1]);

    Http::assertSentCount(1);
});

it('plan_get_creates_default_and_hides_correct_index', function () {
    $p = learnerProject($this->user, ['goal' => 'Ціль', 'quiz' => quizState([quizItem()]), 'roadmap' => ['stages' => []]]);

    $r = $this->getJson("/api/v1/projects/{$p->id}/plan")->assertOk();
    expect(hasKeyDeep($r->json(), 'correct_index'))->toBeFalse()
        ->and($r->json())->not->toHaveKey('roadmap')
        ->and(hasKeyDeep($r->json(), 'anchor'))->toBeFalse()
        ->and($r->json('quiz.current.stem'))->toBe('Питання?');

    $q = learnerProject($this->user, null);
    $this->getJson("/api/v1/projects/{$q->id}/plan")->assertOk()
        ->assertJsonPath('hours_per_week', 5)
        ->assertJsonPath('targets', []);
});

it('plan_foreign_project_404', function () {
    $p = learnerProject(User::factory()->create());
    $this->getJson("/api/v1/projects/{$p->id}/plan")->assertNotFound();
});

it('goal_unclear_after_quiz_keeps_answers', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [], 'probs' => [], 'needs_clarification' => true])]);
    $items = [quizItem(['choice' => 2, 'correct' => true]), quizItem()];
    $p = learnerProject($this->user, ['goal' => 'Стара', 'quiz' => quizState($items, ['finished' => true])]);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['goal' => 'Нечітка'])->assertOk()
        ->assertJsonPath('needs_clarification', true)
        ->assertJsonCount(1, 'quiz.answered');

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'goal_unclear');
    expect(LearnerPlan::first()->quiz['items'])->toHaveCount(1);
});

it('plan_put_self_level_and_known_sections_reach_roadmap_body', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф', 'targets' => [LS1]]);

    $this->putJson("/api/v1/projects/{$p->id}/plan", [
        'self_level' => 'confident',
        'known_sections' => ['toc:v1:1:abcd1234'],
    ])->assertOk()
        ->assertJsonPath('self_level', 'confident')
        ->assertJsonPath('known_sections', ['toc:v1:1:abcd1234']);

    $body = PlanPayload::roadmapBody(LearnerPlan::first());
    expect($body['self_level'])->toBe('confident')
        ->and($body['known_sections'])->toBe(['toc:v1:1:abcd1234']);
});

it('plan_put_self_level_validates', function () {
    $p = learnerProject($this->user, ['goal' => 'Граф']);

    $this->putJson("/api/v1/projects/{$p->id}/plan", ['self_level' => 'guru'])->assertStatus(422);
});

it('chapters_proxy_while_processing', function () {
    Http::fake(['*/quiz/chapters' => Http::response([
        'status' => 'ok', 'chapters' => [['anchor' => 'toc:v1:1:abcd1234', 'title' => 'Розділ 1']],
    ])]);
    $p = learnerProject($this->user, ['goal' => 'Граф'], 'running');

    $this->getJson("/api/v1/projects/{$p->id}/chapters")->assertOk()
        ->assertJsonPath('status', 'ok')->assertJsonPath('chapters.0.title', 'Розділ 1');
});

<?php

use App\Models\LearnerPlan;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

function fakeRoadmap(): array
{
    return ['run_id' => '11111111-1111-4111-8111-111111111111', 'goal' => 'g', 'targets' => [LS1], 'stages' => [], 'skills' => [['id' => 's']]];
}

it('roadmap_without_goal_409_plan_required', function () {
    Http::fake();
    $p = learnerProject($this->user, null);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'plan_required');
    Http::assertNothingSent();
});

it('roadmap_goal_unclear_409', function () {
    Http::fake();
    $p = learnerProject($this->user, ['goal' => 'g', 'needs_clarification' => true]);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'goal_unclear');
    Http::assertNothingSent();
});

it('roadmap_not_ready_409', function () {
    Http::fake();
    $p = learnerProject($this->user, ['goal' => 'g'], 'running');
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'not_ready');
});

it('roadmap_cached_by_hash', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1]]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk()->assertJsonPath('skills.0.id', 's');
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(1);
    Http::assertSent(fn ($r) => $r['render'] === false && $r['goal'] === 'g' && $r['hours_per_week'] == 5 && $r['targets'] === [LS1]);

    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [LS1], 'known' => true])->assertOk();
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(2);
});

it('roadmap_refetches_when_tempo_changes', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1]]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    LearnerPlan::first()->update(['hours_per_week' => 9]);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(2);
});

it('roadmap_hash_includes_run_id_but_body_does_not', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1]]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSent(fn ($r) => ! array_key_exists('run_id', $r->data()));

    $p->book->update(['run_id' => (string) Str::uuid()]);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(2);
});

it('python_run_not_ready_maps_to_not_ready_on_roadmap', function () {
    Http::fake(['*' => Http::response(['code' => 'run_not_ready', 'message' => 'x', 'details' => ['status' => 'running']], 409)]);
    $p = learnerProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")
        ->assertStatus(409)
        ->assertJsonPath('code', 'not_ready')
        ->assertJsonPath('details.status', 'running');
});

it('roadmap_409_quiz_active_until_finished', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1], 'quiz' => quizState([quizItem()])]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'quiz_active');
    Http::assertNothingSent();

    LearnerPlan::first()->update(['quiz' => quizState([quizItem()], ['status' => 'unavailable', 'finished' => true])]);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
});

it('roadmap_resolves_stale_targets_once', function () {
    Http::fake([
        '*/targets' => Http::response(['targets' => [LS2], 'probs' => [], 'needs_clarification' => false]),
        '*/roadmap' => Http::response(fakeRoadmap()),
    ]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [], 'targets_stale' => true]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();

    expect(LearnerPlan::first())->targets_stale->toBeFalse()->targets->toBe([LS2]);
    Http::assertSentCount(2); // targets один раз + roadmap один раз
    Http::assertSent(fn ($r) => str_ends_with($r->url(), '/roadmap') && $r['targets'] === [LS2]);
});

it('roadmap_stale_targets_unclear_goal_409_and_no_roadmap_call', function () {
    Http::fake(['*/targets' => Http::response(['targets' => [], 'probs' => [], 'needs_clarification' => true])]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets_stale' => true]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertStatus(409)->assertJsonPath('code', 'goal_unclear');
    Http::assertSentCount(1);
});

it('roadmap_body_contains_quiz_answers', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $items = [quizItem(['choice' => 2, 'correct' => true]), quizItem(['anchor' => 'toc:v1:3:eeee1111'])];
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1], 'quiz' => quizState($items, ['finished' => true])]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();

    Http::assertSent(fn ($r) => $r['quiz'] === [['anchor' => 'toc:v1:2:abcd1234', 'correct' => true]]);
});

it('roadmap_hash_changes_with_new_answer', function () {
    Http::fake(['*/roadmap' => Http::response(fakeRoadmap())]);
    $items = [quizItem(['choice' => 2, 'correct' => true]), quizItem(['anchor' => 'toc:v1:3:eeee1111'])];
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1], 'quiz' => quizState($items, ['finished' => true])]);

    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(1);

    $items[1]['choice'] = 0;
    $items[1]['correct'] = false;
    LearnerPlan::first()->update(['quiz' => quizState($items, ['finished' => true])]);
    $this->getJson("/api/v1/projects/{$p->id}/roadmap")->assertOk();
    Http::assertSentCount(2);
});

<?php

use App\Models\LearnerPlan;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

it('known_true_adds_known_false_removes_only_from_known', function () {
    $p = learnerProject($this->user, ['goal' => 'g', 'overrides' => ['known' => [LS1], 'unknown' => [LS2]], 'roadmap' => ['x' => 1], 'roadmap_hash' => 'h']);

    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [LS2], 'known' => true])
        ->assertOk()->assertJsonPath('overrides.known', [LS1, LS2]);
    expect(LearnerPlan::first()->roadmap)->toBeNull();
});

it('known_false_removes_from_known_keeps_unknown', function () {
    $p = learnerProject($this->user, ['goal' => 'g', 'overrides' => ['known' => [LS1, LS2], 'unknown' => [LS1]]]);

    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [LS1], 'known' => false])
        ->assertOk()
        ->assertJsonPath('overrides.known', [LS2])
        ->assertJsonPath('overrides.unknown', [LS1]);
});

it('known_validates_input', function () {
    $p = learnerProject($this->user);
    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => ['x'], 'known' => true])->assertStatus(422);
});

it('known_book_not_ready_409', function () {
    $p = learnerProject($this->user, ['goal' => 'g'], 'running');
    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [LS1], 'known' => true])
        ->assertStatus(409)->assertJsonPath('code', 'not_ready');
});

it('known_lowercases_sphere_ids_before_storing', function () {
    $p = learnerProject($this->user, ['goal' => 'g']);
    $lower = 'abcdefab-1111-4111-8111-abcdefabcdef';

    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [strtoupper($lower)], 'known' => true])
        ->assertOk()->assertJsonPath('overrides.known', [$lower]);
    // повторна позначка з іншим регістром не дублює запис
    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [$lower], 'known' => true])
        ->assertOk()->assertJsonPath('overrides.known', [$lower]);
    // зняття працює незалежно від регістру
    $this->postJson("/api/v1/projects/{$p->id}/known", ['sphere_ids' => [strtoupper($lower)], 'known' => false])
        ->assertOk()->assertJsonPath('overrides.known', []);
});

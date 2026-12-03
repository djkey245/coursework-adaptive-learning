<?php

use App\Models\LearnerPlan;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

use App\Learner\PlanPayload;
use App\Models\EditPreview;

function opsOut(): array
{
    return ['kind' => 'ops', 'ops' => [], 'explanation' => 'e', 'diff' => [], 'roadmap_after' => ['stages' => []],
        'overrides_after' => ['known' => [LS1]], 'targets_after' => [LS2]];
}

it('edit_preview_ops_creates_preview', function () {
    Http::fake(['*/edits/preview' => Http::response(opsOut())]);
    $p = learnerProject($this->user, ['goal' => 'g', 'targets' => [LS1]]);

    $r = $this->postJson("/api/v1/projects/{$p->id}/edits/preview", ['message' => 'знаю першу'])->assertOk()
        ->assertJsonPath('kind', 'ops');
    $e = EditPreview::first();
    expect($r->json('preview_id'))->toBe($e->id)->and($e->payload['targets_after'])->toBe([LS2])
        ->and($e->expires_at->isFuture())->toBeTrue();
    Http::assertSent(fn ($req) => $req['message'] === 'знаю першу' && $req['goal'] === 'g' && $req['targets'] === [LS1]);
});

it('edit_preview_clarify_and_rejected_pass_through', function () {
    Http::fake(['*/edits/preview' => Http::sequence()
        ->push(['kind' => 'clarify', 'question' => 'що?'])->push(['kind' => 'rejected', 'reason' => 'ні'])]);
    $p = learnerProject($this->user, ['goal' => 'g']);

    $this->postJson("/api/v1/projects/{$p->id}/edits/preview", ['message' => 'x'])->assertOk()
        ->assertExactJson(['kind' => 'clarify', 'question' => 'що?']);
    $this->postJson("/api/v1/projects/{$p->id}/edits/preview", ['message' => 'x'])->assertOk()
        ->assertExactJson(['kind' => 'rejected', 'reason' => 'ні']);
    expect(EditPreview::count())->toBe(0);
});

it('edit_preview_requires_plan', function () {
    Http::fake();
    $p = learnerProject($this->user, null);
    $this->postJson("/api/v1/projects/{$p->id}/edits/preview", ['message' => 'x'])
        ->assertStatus(409)->assertJsonPath('code', 'plan_required');
});

it('edit_apply_sets_overrides_and_targets', function () {
    $p = learnerProject($this->user, ['goal' => 'g', 'roadmap' => ['x' => 1], 'roadmap_hash' => 'h']);
    $e = EditPreview::create(['project_id' => $p->id, 'payload' => ['overrides_after' => ['known' => [LS1]], 'targets_after' => [LS2], 'plan_hash' => PlanPayload::hash(LearnerPlan::first())], 'expires_at' => now()->addMinutes(15)]);

    $this->postJson("/api/v1/projects/{$p->id}/edits/{$e->id}/apply")->assertOk()
        ->assertJsonPath('overrides.known', [LS1])->assertJsonPath('targets', [LS2]);
    $plan = LearnerPlan::first();
    expect($plan->overrides)->toBe(['known' => [LS1]])->and($plan->targets)->toBe([LS2])->and($plan->roadmap)->toBeNull()
        ->and(EditPreview::count())->toBe(0);
});

it('edit_apply_expired_404', function () {
    $p = learnerProject($this->user);
    $e = EditPreview::create(['project_id' => $p->id, 'payload' => ['overrides_after' => [], 'targets_after' => []], 'expires_at' => now()->subMinute()]);
    $this->postJson("/api/v1/projects/{$p->id}/edits/{$e->id}/apply")->assertNotFound();
});

it('edit_apply_foreign_preview_404', function () {
    $p = learnerProject($this->user);
    $other = learnerProject($this->user);
    $e = EditPreview::create(['project_id' => $other->id, 'payload' => ['overrides_after' => [], 'targets_after' => []], 'expires_at' => now()->addMinutes(5)]);
    $this->postJson("/api/v1/projects/{$p->id}/edits/{$e->id}/apply")->assertNotFound();
});

it('edit_apply_stale_409_and_deletes_preview', function () {
    $p = learnerProject($this->user, ['goal' => 'g']);
    $e = EditPreview::create(['project_id' => $p->id, 'payload' => ['overrides_after' => ['known' => [LS1]], 'targets_after' => [LS2], 'plan_hash' => PlanPayload::hash(LearnerPlan::first())], 'expires_at' => now()->addMinutes(5)]);
    LearnerPlan::first()->update(['hours_per_week' => 9]);

    $this->postJson("/api/v1/projects/{$p->id}/edits/{$e->id}/apply")->assertStatus(409)->assertJsonPath('code', 'preview_stale');
    expect(EditPreview::count())->toBe(0)->and(LearnerPlan::first()->targets)->toBe([]);
});

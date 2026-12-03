<?php

use App\Models\Project;
use App\Models\ProjectBook;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Http\UploadedFile;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Facades\Storage;
use Illuminate\Support\Str;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

const RUN_ID = '11111111-1111-4111-8111-111111111111';

function progressBody(string $status = 'queued', int $seq = 1, string $runId = RUN_ID): array
{
    return [
        'run_id' => $runId, 'seq' => $seq, 'at' => now()->toIso8601String(), 'status' => $status,
        'counts' => ['chunks' => 0], 'eta' => null, 'error' => null, 'active' => [],
        'step_count' => 12, 'steps_done' => 0,
    ];
}

function createRunBody(string $runId = RUN_ID, int $seq = 1): array
{
    return [
        'run_id' => $runId,
        'book_id' => '22222222-2222-4222-8222-222222222222',
        'estimate' => ['pages' => 100, 'chars' => 1000, 'tokens_by_step' => [], 'usd_by_step' => [], 'total_usd' => 1.5],
        'profile' => ['value' => 'humanities', 'source' => 'auto', 'p_humanities' => 0.83],
        'progress' => progressBody('queued', $seq, $runId),
    ];
}

function makeProject(User $user, array $book = [], ?string $runId = null): Project
{
    $runId ??= (string) Str::uuid();
    $project = Project::create(['user_id' => $user->id, 'title' => 'Книга']);
    $project->book()->create(array_merge([
        'run_id' => $runId,
        'book_id' => (string) Str::uuid(),
        'position' => 0,
        'profile' => 'default',
        'p_humanities' => null,
        'estimate' => ['total_usd' => 1],
        'status' => 'running',
        'progress' => progressBody('running', 5, $runId),
        'progress_seq' => 5,
        'progress_at' => now(),
    ], $book));

    return $project;
}

function upload(string $name = 'Книга.pdf', array $extra = [])
{
    return test()->post('/api/v1/projects', array_merge([
        'file' => UploadedFile::fake()->create($name, 100, match (pathinfo($name, PATHINFO_EXTENSION)) {
            'epub' => 'application/epub+zip',
            'txt' => 'text/plain',
            default => 'application/pdf',
        }),
    ], $extra), ['Accept' => 'application/json']);
}

beforeEach(function () {
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

it('upload_creates_project_and_book', function () {
    Http::fake(['*/v1/runs' => Http::response(createRunBody(), 201)]);

    upload('Моя книга.pdf')->assertCreated()
        ->assertJsonPath('title', 'Моя книга')
        ->assertJsonPath('book.run_id', RUN_ID)
        ->assertJsonPath('book.profile', 'humanities')
        ->assertJsonPath('book.p_humanities', 0.83)
        ->assertJsonPath('book.status', 'queued')
        ->assertJsonPath('book.estimate.total_usd', 1.5)
        ->assertJsonPath('book.progress.seq', 1);

    $book = ProjectBook::first();
    expect($book->progress_seq)->toBe(1)->and($book->position)->toBe(0);
    Http::assertSent(fn ($r) => collect($r->data())->contains(fn ($p) => ($p['name'] ?? null) === 'profile' && $p['contents'] === 'auto'));
});

it('upload_title_from_file_name_without_underscores', function () {
    Http::fake(['*/v1/runs' => Http::response(createRunBody(), 201)]);

    upload('Effektivnaja_rabota__s_kodom-2009.pdf')->assertCreated()
        ->assertJsonPath('title', 'Effektivnaja rabota s kodom-2009');
});

it('upload_uses_explicit_title', function () {
    Http::fake(['*/v1/runs' => Http::response(createRunBody(), 201)]);

    upload('a.pdf', ['title' => 'Власна назва', 'profile' => 'default'])->assertCreated()
        ->assertJsonPath('title', 'Власна назва');
});

it('upload_does_not_store_file', function () {
    Storage::fake('local');
    Storage::fake('public');
    Http::fake(['*/v1/runs' => Http::response(createRunBody(), 201)]);

    upload()->assertCreated();

    expect(Storage::disk('local')->allFiles())->toBe([])
        ->and(Storage::disk('public')->allFiles())->toBe([]);
});

it('python_book_too_large_maps_to_422_and_no_project', function () {
    Http::fake(['*/v1/runs' => Http::response(['code' => 'book_too_large', 'message' => 'x', 'details' => ['pages' => 9999]], 413)]);

    upload()->assertStatus(422)->assertJsonPath('code', 'book_too_large');
    expect(Project::count())->toBe(0)->and(ProjectBook::count())->toBe(0);
});

it('payload_too_large_maps_to_book_too_large', function () {
    Http::fake(['*/v1/runs' => Http::response(['code' => 'payload_too_large', 'message' => 'x', 'details' => []], 413)]);

    upload()->assertStatus(422)->assertJsonPath('code', 'book_too_large');
    expect(Project::count())->toBe(0);
});

it('other_python_codes_map_to_422', function (string $code) {
    Http::fake(['*/v1/runs' => Http::response(['code' => $code, 'message' => 'x', 'details' => []], 400)]);

    upload()->assertStatus(422)->assertJsonPath('code', $code);
})->with(['scan_not_supported', 'unsupported_format', 'cost_over_limit']);

it('epub_accepted_txt_rejected', function () {
    Http::fake(['*/v1/runs' => Http::response(createRunBody(), 201)]);

    upload('book.epub')->assertCreated();
    upload('notes.txt')->assertStatus(422)->assertJsonPath('code', 'validation_error');
    Http::assertSentCount(1);
});

it('upload_rejects_bad_profile', function () {
    upload('a.pdf', ['profile' => 'x'])->assertStatus(422);
});

it('index_lists_only_own_projects', function () {
    $mine = makeProject($this->user);
    makeProject(User::factory()->create());

    $this->getJson('/api/v1/projects')->assertOk()
        ->assertJsonCount(1, 'data')
        ->assertJsonPath('data.0.id', $mine->id);
});

it('foreign_project_is_404', function () {
    $foreign = makeProject(User::factory()->create());

    $this->getJson("/api/v1/projects/{$foreign->id}")->assertStatus(404)->assertJsonPath('code', 'not_found');
    $this->patchJson("/api/v1/projects/{$foreign->id}", ['title' => 'x'])->assertStatus(404);
    $this->deleteJson("/api/v1/projects/{$foreign->id}")->assertStatus(404);
    $this->postJson("/api/v1/projects/{$foreign->id}/retry")->assertStatus(404);
    $this->postJson("/api/v1/projects/{$foreign->id}/reprocess")->assertStatus(404);
});

it('show_catches_up_when_progress_stale', function () {
    $project = makeProject($this->user);
    Http::fake(["*/v1/runs/{$project->book->run_id}" => Http::response(progressBody('done', 9, $project->book->run_id), 200)]);

    $this->travel(31)->seconds();
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk()
        ->assertJsonPath('book.status', 'done');

    Http::assertSentCount(1);
    expect($project->book->fresh()->progress_seq)->toBe(9);

    // done — більше не наздоганяємо
    $this->travel(60)->seconds();
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk();
    Http::assertSentCount(1);
});

it('show_does_not_catch_up_when_fresh', function () {
    $project = makeProject($this->user);
    Http::fake();

    $this->getJson("/api/v1/projects/{$project->id}")->assertOk()->assertJsonPath('book.status', 'running');
    Http::assertNothingSent();
});

it('catch_up_ignores_older_seq', function () {
    $project = makeProject($this->user);
    Http::fake(["*/v1/runs/{$project->book->run_id}" => Http::response(progressBody('queued', 3, $project->book->run_id), 200)]);

    $this->travel(31)->seconds();
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk()->assertJsonPath('book.status', 'running');

    $book = $project->book->fresh();
    expect($book->progress_seq)->toBe(5)->and($book->status)->toBe('running');
});

it('retry_applies_progress', function () {
    $project = makeProject($this->user, ['status' => 'failed', 'progress_seq' => 5]);
    Http::fake(["*/v1/runs/{$project->book->run_id}/retry" => Http::response(progressBody('queued', 6, $project->book->run_id), 200)]);

    $this->postJson("/api/v1/projects/{$project->id}/retry")->assertOk()
        ->assertJsonPath('book.status', 'queued');
});

it('retry_not_retryable_is_409', function () {
    $project = makeProject($this->user, ['status' => 'failed']);
    Http::fake(['*/retry' => Http::response(['code' => 'not_retryable', 'message' => 'x', 'details' => []], 409)]);

    $this->postJson("/api/v1/projects/{$project->id}/retry")->assertStatus(409)->assertJsonPath('code', 'not_retryable');
});

it('reprocess_is_409_reupload_required', function () {
    $project = makeProject($this->user);
    Http::fake();

    $this->postJson("/api/v1/projects/{$project->id}/reprocess")->assertStatus(409)
        ->assertJsonPath('code', 'reupload_required');
    Http::assertNothingSent();
});

it('patch_renames_project', function () {
    $project = makeProject($this->user);

    $this->patchJson("/api/v1/projects/{$project->id}", ['title' => 'Нова'])->assertOk()->assertJsonPath('title', 'Нова');
    $this->patchJson("/api/v1/projects/{$project->id}", ['title' => ''])->assertStatus(422);
});

it('soft_deleted_is_404', function () {
    $project = makeProject($this->user);

    $this->deleteJson("/api/v1/projects/{$project->id}")->assertNoContent();

    $this->getJson("/api/v1/projects/{$project->id}")->assertStatus(404);
    $this->getJson('/api/v1/projects')->assertJsonCount(0, 'data');
    expect(Project::withTrashed()->count())->toBe(1);
});

it('non_uuid_project_id_is_404', function () {
    Sanctum::actingAs(User::factory()->create());

    $this->getJson('/api/v1/projects/not-a-uuid')->assertNotFound()->assertJsonPath('code', 'not_found');
});

it('empty_python_objects_serialize_as_json_objects', function () {
    $project = makeProject($this->user, [
        'progress' => progressBody('running', 5) + [],
        'estimate' => ['total_usd' => 1, 'usd_by_step' => [], 'tokens_by_step' => []],
    ]);
    $book = $project->book;
    $book->update(['progress' => array_merge($book->progress, ['counts' => [], 'eta' => []])]);

    $raw = $this->getJson("/api/v1/projects/{$project->id}")->assertOk()->getContent();

    expect($raw)->toContain('"counts":{}')
        ->and($raw)->toContain('"eta":{}')
        ->and($raw)->toContain('"usd_by_step":{}')
        ->and($raw)->toContain('"active":[]');
});

it('show_returns_stored_progress_when_catch_up_python_down', function () {
    $project = makeProject($this->user);
    Http::fake(['*' => Http::response(['code' => 'x', 'message' => 'y', 'details' => []], 503)]);

    $this->travel(31)->seconds();
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk()
        ->assertJsonPath('book.status', 'running');

    expect($project->book->fresh()->progress_seq)->toBe(5);
});

it('catch_up_same_seq_bumps_progress_at_and_does_not_repoll', function () {
    $project = makeProject($this->user);
    Http::fake(["*/v1/runs/{$project->book->run_id}" => Http::response(progressBody('running', 5, $project->book->run_id), 200)]);

    $this->travel(31)->seconds();
    $before = $project->book->fresh()->progress_at;
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk();
    expect($project->book->fresh()->progress_at->gt($before))->toBeTrue();

    $this->travel(10)->seconds();
    $this->getJson("/api/v1/projects/{$project->id}")->assertOk();
    Http::assertSentCount(1);
});

it('project_resource_has_updated_at_and_plan_slice', function () {
    $with = learnerProject($this->user, ['goal' => 'Вивчити граф', 'roadmap' => ['stages' => []]]);
    $without = learnerProject($this->user, null);

    $this->getJson("/api/v1/projects/{$with->id}")->assertOk()
        ->assertJsonPath('plan.goal', 'Вивчити граф')
        ->assertJsonPath('plan.has_roadmap', true)
        ->assertJsonStructure(['updated_at']);
    $this->getJson("/api/v1/projects/{$without->id}")->assertOk()
        ->assertJsonPath('plan.goal', null)
        ->assertJsonPath('plan.has_roadmap', false);
});

it('index_loads_plan_without_n_plus_one', function () {
    foreach (range(1, 3) as $_) {
        learnerProject($this->user, ['goal' => 'g']);
    }
    DB::enableQueryLog();
    $this->getJson('/api/v1/projects')->assertOk()->assertJsonCount(3, 'data')
        ->assertJsonPath('data.0.plan.goal', 'g');
    $plans = collect(DB::getQueryLog())->filter(fn ($q) => str_contains($q['query'], 'learner_plans'))->count();
    expect($plans)->toBe(1);
});

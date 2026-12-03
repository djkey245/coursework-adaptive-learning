<?php

use App\Events\ProjectProgressUpdated;
use App\Knowledge\ProgressSync;
use App\Models\Project;
use App\Models\ProjectBook;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Event;
use Illuminate\Support\Str;

uses(RefreshDatabase::class);

const WH_SECRET = 'test-webhook-secret';
const WH_URL = '/api/internal/knowledge/webhook';

function whBook(int $seq = 5): ProjectBook
{
    $user = User::factory()->create();
    $project = Project::create(['user_id' => $user->id, 'title' => 'Книга']);

    return $project->book()->create([
        'run_id' => (string) Str::uuid(), 'book_id' => (string) Str::uuid(), 'position' => 0,
        'profile' => 'default', 'estimate' => ['total_usd' => 1], 'status' => 'running',
        'progress' => ['seq' => $seq], 'progress_seq' => $seq, 'progress_at' => now(),
    ]);
}

/** Тіло RunProgress, як його шле Python (run_id і seq — на верхньому рівні). */
function whEvent(ProjectBook $pb, int $seq, string $status = 'running'): array
{
    return [
        'run_id' => $pb->run_id, 'seq' => $seq, 'at' => now()->toIso8601String(), 'status' => $status,
        'counts' => ['chunks' => 612, 'units' => 188],
        'eta' => ['seconds_left' => 34, 'basis' => 'observed', 'starts_in' => null],
        'error' => null, 'active' => [], 'step_count' => 12, 'steps_done' => 5,
    ];
}

/** Підпис так само, як al.webhook.sign: sha256=hex(hmac(secret, "{ts}.{body}")). */
function whPost(string $body, ?int $ts = null, ?string $sig = null, bool $headers = true)
{
    $ts ??= time();
    $sig ??= 'sha256='.hash_hmac('sha256', $ts.'.'.$body, WH_SECRET);
    $server = $headers ? ['HTTP_X_AL_TIMESTAMP' => (string) $ts, 'HTTP_X_AL_SIGNATURE' => $sig] : [];

    return test()->call('POST', WH_URL, [], [], [], $server + ['CONTENT_TYPE' => 'application/json', 'HTTP_ACCEPT' => 'application/json'], $body);
}

beforeEach(fn () => config(['knowledge.webhook_secret' => WH_SECRET]));

it('valid_signature_updates_progress_and_broadcasts', function () {
    Event::fake([ProjectProgressUpdated::class]);
    $pb = whBook();

    whPost(json_encode(whEvent($pb, 6)))->assertNoContent();

    $pb->refresh();
    expect($pb->progress_seq)->toBe(6)->and($pb->progress['counts']['units'])->toBe(188);
    Event::assertDispatched(ProjectProgressUpdated::class, function ($e) use ($pb) {
        return $e->broadcastOn()[0]->name === 'private-projects.'.$pb->project_id
            && $e->broadcastAs() === 'progress'
            && $e->broadcastWith()['eta']['seconds_left'] === 34
            && $e->broadcastWith()['counts']['chunks'] === 612;
    });
});

it('bad_signature_401', function () {
    $pb = whBook();
    whPost(json_encode(whEvent($pb, 6)), sig: 'sha256='.str_repeat('0', 64))
        ->assertStatus(401)->assertJsonPath('code', 'invalid_signature');
    expect($pb->fresh()->progress_seq)->toBe(5);
});

it('old_timestamp_401', function () {
    $pb = whBook();
    whPost(json_encode(whEvent($pb, 6)), ts: time() - 301)
        ->assertStatus(401)->assertJsonPath('code', 'invalid_signature');
});

it('missing_headers_401', function () {
    $pb = whBook();
    whPost(json_encode(whEvent($pb, 6)), headers: false)
        ->assertStatus(401)->assertJsonPath('code', 'invalid_signature');
});

it('non_integer_timestamp_401', function () {
    $pb = whBook();
    $body = json_encode(whEvent($pb, 6));
    $sig = 'sha256='.hash_hmac('sha256', 'abc.'.$body, WH_SECRET);
    test()->call('POST', WH_URL, [], [], [], [
        'HTTP_X_AL_TIMESTAMP' => 'abc', 'HTTP_X_AL_SIGNATURE' => $sig, 'CONTENT_TYPE' => 'application/json',
    ], $body)->assertStatus(401);
});

it('unknown_run_204', function () {
    Event::fake([ProjectProgressUpdated::class]);
    $body = json_encode(whEvent(new ProjectBook(['run_id' => (string) Str::uuid()]), 6));
    whPost($body)->assertNoContent();
    Event::assertNotDispatched(ProjectProgressUpdated::class);
});

it('malformed_run_id_204', function () {
    $body = json_encode(['run_id' => 'not-a-uuid', 'seq' => 1, 'status' => 'running']);
    whPost($body)->assertNoContent();
});

it('stale_seq_ignored_and_not_broadcast', function () {
    Event::fake([ProjectProgressUpdated::class]);
    $pb = whBook(5);

    whPost(json_encode(whEvent($pb, 5)))->assertNoContent();
    whPost(json_encode(whEvent($pb, 3)))->assertNoContent();

    expect($pb->fresh()->progress_seq)->toBe(5);
    Event::assertNotDispatched(ProjectProgressUpdated::class);
});

it('concurrent_same_seq_applies_once', function () {
    $pb = whBook(5);
    $sync = app(ProgressSync::class);

    expect($sync->apply($pb, whEvent($pb, 6)))->toBeTrue()
        ->and($sync->apply($pb, whEvent($pb, 6)))->toBeFalse();
});

it('done_clears_book_cache', function () {
    Event::fake([ProjectProgressUpdated::class]);
    $pb = whBook();
    foreach (['graph', 'report', 'skills'] as $k) {
        Cache::put("project:{$pb->project_id}:{$k}", 'x', 600);
    }
    Cache::put("project:{$pb->project_id}:other", 'x', 600);

    whPost(json_encode(whEvent($pb, 6, 'done')))->assertNoContent();

    foreach (['graph', 'report', 'skills'] as $k) {
        expect(Cache::has("project:{$pb->project_id}:{$k}"))->toBeFalse();
    }
    expect(Cache::has("project:{$pb->project_id}:other"))->toBeTrue();
});

it('running_keeps_cache', function () {
    Event::fake([ProjectProgressUpdated::class]);
    $pb = whBook();
    Cache::put("project:{$pb->project_id}:graph", 'x', 600);
    whPost(json_encode(whEvent($pb, 6)))->assertNoContent();
    expect(Cache::has("project:{$pb->project_id}:graph"))->toBeTrue();
});

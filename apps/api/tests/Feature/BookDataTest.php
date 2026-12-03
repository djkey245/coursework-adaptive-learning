<?php

use App\Models\Project;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Cache;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

const BD_SPHERE = '33333333-3333-4333-8333-333333333333';

beforeEach(function () {
    Cache::flush();
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
});

function bookProject(User $user, string $status = 'done')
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

    return $project;
}

it('graph_not_ready_409_without_python_call', function () {
    Http::fake();
    $p = bookProject($this->user, 'running');

    $this->getJson("/api/v1/projects/{$p->id}/graph")
        ->assertStatus(409)
        ->assertJsonPath('code', 'not_ready');

    Http::assertNothingSent();
});

it('graph_cached_second_call_no_http', function () {
    Http::fake(['*' => Http::response(['nodes' => [], 'edges' => []])]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/graph")->assertOk()->assertJson(['nodes' => []]);
    $this->getJson("/api/v1/projects/{$p->id}/graph")->assertOk();

    Http::assertSentCount(1);
});

it('report_and_skills_are_proxied_and_cached', function () {
    Http::fake(['*' => Http::response(['ok' => true])]);
    $p = bookProject($this->user);

    foreach (['report', 'skills'] as $path) {
        $this->getJson("/api/v1/projects/{$p->id}/{$path}")->assertOk();
        $this->getJson("/api/v1/projects/{$p->id}/{$path}")->assertOk();
    }

    Http::assertSentCount(2);
});

it('sphere_cached_one_hour', function () {
    Http::fake(['*' => Http::response(['sphere_id' => BD_SPHERE])]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/spheres/".BD_SPHERE)->assertOk();
    $this->getJson("/api/v1/projects/{$p->id}/spheres/".BD_SPHERE)->assertOk();
    Http::assertSentCount(1);

    $this->travel(61)->minutes();
    $this->getJson("/api/v1/projects/{$p->id}/spheres/".BD_SPHERE)->assertOk();
    Http::assertSentCount(2);
});

it('foreign_project_404', function () {
    Http::fake();
    $p = bookProject(User::factory()->create());

    $this->getJson("/api/v1/projects/{$p->id}/graph")->assertNotFound();
    $this->getJson("/api/v1/projects/{$p->id}/spheres/".BD_SPHERE)->assertNotFound();
    Http::assertNothingSent();
});

it('python_run_not_ready_maps_to_not_ready', function () {
    Http::fake(['*' => Http::response(['code' => 'run_not_ready', 'message' => 'x', 'details' => []], 409)]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/report")
        ->assertStatus(409)
        ->assertJsonPath('code', 'not_ready');
});

it('other_python_errors_pass_through', function () {
    Http::fake(['*' => Http::response(['code' => 'sphere_not_found', 'message' => 'x', 'details' => []], 404)]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/spheres/".BD_SPHERE)
        ->assertNotFound()
        ->assertJsonPath('code', 'sphere_not_found');
});

it('report_restores_empty_unit_types_as_object', function () {
    Http::fake(['*' => Http::response('{"unit_types": {}, "spheres": []}', 200, ['Content-Type' => 'application/json'])]);
    $p = bookProject($this->user);

    $res = $this->get("/api/v1/projects/{$p->id}/report")->assertOk();
    expect($res->getContent())->toContain('"unit_types":{}');
});

it('pages_text_proxied_with_range', function () {
    Http::fake(['*' => Http::response(['format' => 'pdf', 'page_count' => 9, 'start' => 3, 'end' => 4, 'pages' => []])]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/pages?start=3&end=4")->assertOk()->assertJsonPath('end', 4);
    $this->getJson("/api/v1/projects/{$p->id}/pages?start=3&end=4")->assertOk();

    Http::assertSentCount(1);
    Http::assertSent(fn ($r) => str_contains($r->url(), "/v1/runs/{$p->book->run_id}/pages?start=3&end=4"));
});

it('pages_pdf_streams_bytes', function () {
    Http::fake(['*' => Http::response('%PDF-1.7 bytes', 200, ['Content-Type' => 'application/pdf'])]);
    $p = bookProject($this->user);

    $res = $this->get("/api/v1/projects/{$p->id}/pages.pdf?start=1&end=2");

    $res->assertOk()->assertHeader('Content-Type', 'application/pdf');
    expect($res->getContent())->toBe('%PDF-1.7 bytes');
    Http::assertSent(fn ($r) => str_contains($r->url(), '/pages.pdf?start=1&end=2'));
});

it('pages_validate_range_and_map_python_errors', function () {
    Http::fake(['*' => Http::response(['code' => 'not_pdf', 'message' => 'Книга не у форматі PDF.', 'details' => []], 409)]);
    $p = bookProject($this->user);

    $this->getJson("/api/v1/projects/{$p->id}/pages?start=5&end=2")->assertStatus(422);
    $this->getJson("/api/v1/projects/{$p->id}/pages.pdf?start=1&end=2")
        ->assertStatus(409)
        ->assertJsonPath('code', 'not_pdf');
});

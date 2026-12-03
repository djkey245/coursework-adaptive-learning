<?php

use App\Http\Controllers\TopicCheckController;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Http;
use Illuminate\Support\Str;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    $this->user = User::factory()->create();
    Sanctum::actingAs($this->user);
    $this->sphere = (string) Str::uuid();
});

function topicQuestions(int $n): array
{
    return array_map(fn ($i) => [
        'id' => (string) Str::uuid(), 'stem' => "Питання {$i}?", 'options' => ['а', 'б', 'в', 'г'],
        'correct_index' => 1, 'quote' => "цитата {$i}", 'page_start' => 10 + $i, 'page_end' => 11 + $i,
    ], range(1, $n));
}

function startCheck($test, string $projectId): array
{
    return $test->postJson("/api/v1/projects/{$projectId}/spheres/{$test->sphere}/check")->assertOk()->json();
}

it('start_returns_questions_without_answers', function () {
    Http::fake(['*/quiz' => Http::response(['questions' => topicQuestions(5)])]);
    $p = learnerProject($this->user);

    $check = startCheck($this, $p->id);

    Http::assertSent(fn ($r) => str_ends_with($r->url(), "/spheres/{$this->sphere}/quiz") && $r['size'] === 5);
    expect($check['questions'])->toHaveCount(5)->and($check['result'])->toBeNull()
        ->and(hasKeyDeep($check, 'correct_index'))->toBeFalse()
        ->and(hasKeyDeep($check, 'quote'))->toBeFalse();
});

it('answers_grade_and_give_verdict_at_the_end', function () {
    $qs = topicQuestions(5);
    Http::fake(['*/quiz' => Http::response(['questions' => $qs])]);
    $p = learnerProject($this->user);
    $check = startCheck($this, $p->id);

    foreach ($qs as $i => $q) {
        $r = $this->postJson("/api/v1/projects/{$p->id}/checks/{$check['id']}/answer", [
            'item_id' => $q['id'], 'choice_index' => $i < 4 ? 1 : 0,
        ])->assertOk();
        expect($r->json('correct'))->toBe($i < 4)->and($r->json('quote'))->toBe($q['quote'])
            ->and($r->json('page_start'))->toBe($q['page_start']);
    }

    expect($r->json('check.result'))->toBe(['correct' => 4, 'total' => 5, 'verdict' => 'known']);
});

it('answer_twice_or_foreign_check_fails', function () {
    $qs = topicQuestions(5);
    Http::fake(['*/quiz' => Http::response(['questions' => $qs])]);
    $p = learnerProject($this->user);
    $check = startCheck($this, $p->id);
    $body = ['item_id' => $qs[0]['id'], 'choice_index' => 1];

    $this->postJson("/api/v1/projects/{$p->id}/checks/{$check['id']}/answer", $body)->assertOk();
    $this->postJson("/api/v1/projects/{$p->id}/checks/{$check['id']}/answer", $body)
        ->assertStatus(409)->assertJsonPath('code', 'no_question');

    $other = learnerProject($this->user);
    $this->postJson("/api/v1/projects/{$other->id}/checks/{$check['id']}/answer", $body)
        ->assertStatus(404)->assertJsonPath('code', 'check_not_found');
});

it('start_requires_ready_book', function () {
    Http::fake();
    $p = learnerProject($this->user, ['goal' => 'g'], 'running');

    $this->postJson("/api/v1/projects/{$p->id}/spheres/{$this->sphere}/check")
        ->assertStatus(409)->assertJsonPath('code', 'not_ready');
    Http::assertNothingSent();
});

it('verdict_thresholds', function () {
    expect(TopicCheckController::verdict(5, 5))->toBe('known')
        ->and(TopicCheckController::verdict(4, 5))->toBe('known')
        ->and(TopicCheckController::verdict(3, 5))->toBe('review')
        ->and(TopicCheckController::verdict(2, 5))->toBe('focus')
        ->and(TopicCheckController::verdict(0, 0))->toBe('focus');
});

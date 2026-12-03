<?php

use App\Mail\LoginCodeMail;
use App\Models\LoginCode;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Log;
use Illuminate\Support\Facades\Mail;
use Illuminate\Support\Facades\RateLimiter;

uses(RefreshDatabase::class);

beforeEach(function () {
    Mail::fake();
});

/** Просить код і повертає його з надісланого (фейкового) листа. */
function requestCode(string $email = 'a@example.com'): string
{
    test()->postJson('/api/v1/auth/code', ['email' => $email])->assertStatus(202);
    $code = null;
    Mail::assertSent(LoginCodeMail::class, function (LoginCodeMail $mail) use (&$code, $email) {
        if ($mail->hasTo($email)) {
            $code = $mail->code;
        }

        return true;
    });

    return $code;
}

it('code_returns_202_for_unknown_email', function () {
    $this->postJson('/api/v1/auth/code', ['email' => 'new@example.com'])
        ->assertStatus(202)
        ->assertExactJson([]);

    Mail::assertSent(LoginCodeMail::class, fn ($m) => $m->hasTo('new@example.com') && preg_match('/^\d{6}$/', $m->code));
    expect(User::count())->toBe(0);
});

it('відхиляє невалідний email', function () {
    $this->postJson('/api/v1/auth/code', ['email' => 'nope'])
        ->assertStatus(422)
        ->assertJsonPath('code', 'validation_error');
});

it('зберігає лише хеш коду', function () {
    $code = requestCode();

    $row = LoginCode::firstOrFail();
    expect($row->code_hash)->toBe(hash_hmac('sha256', $code, config('app.key')))
        ->and($row->code_hash)->not->toContain($code)
        ->and($row->attempts)->toBe(0);
});

it('second_code_within_minute_is_429', function () {
    $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])->assertStatus(202);

    $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])
        ->assertStatus(429)
        ->assertJsonPath('code', 'too_many_requests')
        ->assertJsonStructure(['details' => ['retry_after']]);
});

it('sixth_code_in_hour_is_429', function () {
    foreach (range(1, 5) as $i) {
        $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])->assertStatus(202);
        $this->travel(61)->seconds();
    }

    $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])
        ->assertStatus(429)
        ->assertJsonPath('code', 'too_many_requests')
        ->assertJsonStructure(['details' => ['retry_after']]);
});

it('ліміт 20 на годину з одного IP', function () {
    foreach (range(1, 20) as $i) {
        $this->postJson('/api/v1/auth/code', ['email' => "u{$i}@example.com"])->assertStatus(202);
    }

    $this->postJson('/api/v1/auth/code', ['email' => 'u21@example.com'])
        ->assertStatus(429)
        ->assertJsonStructure(['details' => ['retry_after']]);
});

it('verify_creates_user_and_returns_token_with_device_name', function () {
    $code = requestCode();

    $res = $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'ipad'])
        ->assertOk()
        ->assertJsonStructure(['token', 'user' => ['id', 'email', 'name']])
        ->assertJsonPath('user.email', 'a@example.com');

    expect(User::where('email', 'a@example.com')->exists())->toBeTrue();
    $this->withToken($res->json('token'))->getJson('/api/v1/me')->assertOk()->assertJsonPath('email', 'a@example.com');
    expect(LoginCode::firstOrFail()->consumed_at)->not->toBeNull();
});

it('verify_without_device_name_starts_session', function () {
    $code = requestCode();
    $headers = ['Referer' => 'http://localhost:5173'];

    $this->withHeaders($headers)->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code])
        ->assertOk()
        ->assertJsonMissingPath('token')
        ->assertJsonPath('user.email', 'a@example.com');

    $this->withHeaders($headers)->getJson('/api/v1/me')->assertOk()->assertJsonPath('email', 'a@example.com');
});

it('використаний код вдруге не приймається', function () {
    $code = requestCode();
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])->assertOk();

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])
        ->assertStatus(422)
        ->assertJsonPath('code', 'code_expired');
});

it('wrong_code_returns_invalid_code', function () {
    $code = requestCode();
    $wrong = $code === '000000' ? '111111' : '000000';

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $wrong, 'device_name' => 'x'])
        ->assertStatus(422)
        ->assertJsonPath('code', 'invalid_code');
    expect(LoginCode::firstOrFail()->attempts)->toBe(1);
});

it('wrong_code_five_times_burns_code', function () {
    $code = requestCode();
    $wrong = $code === '000000' ? '111111' : '000000';

    foreach (range(1, 4) as $i) {
        $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $wrong, 'device_name' => 'x'])
            ->assertJsonPath('code', 'invalid_code');
    }
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $wrong, 'device_name' => 'x'])
        ->assertStatus(422)->assertJsonPath('code', 'code_expired');

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])
        ->assertStatus(422)->assertJsonPath('code', 'code_expired');
});

it('expired_code_rejected', function () {
    $code = requestCode();
    $this->travel(11)->minutes();

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])
        ->assertStatus(422)
        ->assertJsonPath('code', 'code_expired');
});

it('verify без запиту коду дає code_expired', function () {
    $this->postJson('/api/v1/auth/verify', ['email' => 'zzz@example.com', 'code' => '123456', 'device_name' => 'x'])
        ->assertStatus(422)
        ->assertJsonPath('code', 'code_expired');
});

it('new_code_invalidates_previous', function () {
    $first = requestCode();
    $second = $first;
    while ($second === $first) {
        $this->travel(61)->seconds();
        Mail::fake();
        $second = requestCode();
    }

    // старий код більше не підходить до чинного запису, а попередній запис спожито
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $first, 'device_name' => 'x'])
        ->assertStatus(422)->assertJsonPath('code', 'invalid_code');
    expect(LoginCode::whereNull('consumed_at')->count())->toBe(1);
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $second, 'device_name' => 'x'])->assertOk();
});

it('verify_throttled_per_email_after_ten_attempts', function () {
    foreach (range(1, 10) as $i) {
        $this->postJson('/api/v1/auth/verify', ['email' => 'nobody@example.com', 'code' => '123456', 'device_name' => 'x'])
            ->assertStatus(422);
    }

    $this->postJson('/api/v1/auth/verify', ['email' => 'nobody@example.com', 'code' => '123456', 'device_name' => 'x'])
        ->assertStatus(429)
        ->assertJsonPath('code', 'too_many_requests')
        ->assertJsonStructure(['details' => ['retry_after']]);
});

it('throttled_verify_does_not_touch_code_row', function () {
    $code = requestCode();
    RateLimiter::increment('auth-verify:email:a@example.com', 60, 10);

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code === '000000' ? '111111' : '000000'])
        ->assertStatus(429);

    $row = LoginCode::firstOrFail();
    expect($row->attempts)->toBe(0)->and($row->consumed_at)->toBeNull();
});

it('verify_throttled_per_ip_after_thirty_attempts', function () {
    foreach (range(1, 30) as $i) {
        $this->postJson('/api/v1/auth/verify', ['email' => "u{$i}@example.com", 'code' => '123456'])
            ->assertStatus(422);
    }

    $this->postJson('/api/v1/auth/verify', ['email' => 'u31@example.com', 'code' => '123456', 'device_name' => 'x'])
        ->assertStatus(429)
        ->assertJsonStructure(['details' => ['retry_after']]);
});

it('лічильник збільшується до перевірки (hit-first)', function () {
    $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])->assertStatus(202);
    expect(RateLimiter::attempts('auth-code:min:a@example.com'))->toBe(1);

    $this->postJson('/api/v1/auth/code', ['email' => 'a@example.com'])->assertStatus(429);
    expect(RateLimiter::attempts('auth-code:min:a@example.com'))->toBe(2);
});

it('logout_revokes_token', function () {
    $code = requestCode();
    $token = $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])->json('token');

    $this->withToken($token)->postJson('/api/v1/auth/logout')->assertNoContent();

    $this->app['auth']->forgetGuards();
    $this->withToken($token)->getJson('/api/v1/me')->assertStatus(401)->assertJsonPath('code', 'unauthorized');
});

it('me без автентифікації дає 401', function () {
    $this->getJson('/api/v1/me')->assertStatus(401);
});

it('code_not_in_logs', function () {
    Log::spy();
    $code = requestCode();
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'x'])->assertOk();

    foreach (['info', 'debug', 'warning', 'error', 'notice'] as $level) {
        Log::shouldNotHaveReceived($level, fn (...$args) => str_contains(json_encode($args), $code));
    }
});

it('лист українською з кодом у темі й тілі', function () {
    $code = requestCode();

    Mail::assertSent(LoginCodeMail::class, function (LoginCodeMail $mail) use ($code) {
        $mail->assertHasSubject("Код входу: {$code}");
        $mail->assertSeeInHtml($code);

        return true;
    });
});

it('verify_without_device_name_and_session_does_not_consume_code', function () {
    $code = requestCode();

    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code])
        ->assertStatus(422)
        ->assertJsonPath('code', 'device_name_required');

    expect(LoginCode::firstOrFail()->consumed_at)->toBeNull();
    $this->postJson('/api/v1/auth/verify', ['email' => 'a@example.com', 'code' => $code, 'device_name' => 'ipad'])
        ->assertOk()->assertJsonStructure(['token']);
});

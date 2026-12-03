<?php

namespace App\Http\Controllers;

use App\Http\ApiError;
use App\Mail\LoginCodeMail;
use App\Models\LoginCode;
use App\Models\User;
use Illuminate\Http\JsonResponse;
use Illuminate\Http\Request;
use Illuminate\Http\Response;
use Illuminate\Support\Facades\Auth;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Mail;
use Illuminate\Support\Facades\RateLimiter;
use Illuminate\Support\Str;
use Laravel\Sanctum\PersonalAccessToken;

class AuthController extends Controller
{
    /** Ліміти запитів коду: [ключ, максимум, вікно в секундах]. */
    private function codeLimits(string $email, string $ip): array
    {
        return [
            ["auth-code:min:{$email}", 1, 60],
            ["auth-code:hour:{$email}", 5, 3600],
            ["auth-code:ip:{$ip}", 20, 3600],
        ];
    }

    /** Ліміти перевірки коду: [ключ, максимум, вікно в секундах]. */
    private function verifyLimits(string $email, string $ip): array
    {
        return [
            ["auth-verify:email:{$email}", 10, 60],
            ["auth-verify:ip:{$ip}", 30, 60],
        ];
    }

    /**
     * Спершу лічильник збільшується, потім порівнюється з лімітом (атомарно,
     * без розриву між перевіркою й записом). Перевищення дає 429 з retry_after.
     *
     * @param  list<array{string, int, int}>  $limits
     */
    private function throttle(array $limits): ?JsonResponse
    {
        foreach ($limits as [$key, $max, $window]) {
            if (RateLimiter::increment($key, $window) > $max) {
                return ApiError::response(
                    'too_many_requests',
                    'Забагато запитів. Спробуйте пізніше',
                    ['retry_after' => max(1, RateLimiter::availableIn($key))],
                    429,
                );
            }
        }

        return null;
    }

    public function requestCode(Request $request): JsonResponse
    {
        $data = $request->validate(['email' => ['required', 'email:rfc', 'max:255']]);
        $email = Str::lower($data['email']);

        if ($tooMany = $this->throttle($this->codeLimits($email, (string) $request->ip()))) {
            return $tooMany;
        }

        $code = str_pad((string) random_int(0, 999999), 6, '0', STR_PAD_LEFT);

        DB::transaction(function () use ($email, $code) {
            LoginCode::where('email', $email)->whereNull('consumed_at')->update(['consumed_at' => now()]);
            LoginCode::create([
                'email' => $email,
                'code_hash' => LoginCode::hash($code),
                'expires_at' => now()->addMinutes(LoginCode::TTL_MINUTES),
            ]);
        });

        Mail::to($email)->send(new LoginCodeMail($code));

        return response()->json(new \stdClass, 202);
    }

    public function verify(Request $request): JsonResponse
    {
        $data = $request->validate([
            'email' => ['required', 'email:rfc', 'max:255'],
            'code' => ['required', 'digits:6'],
            'device_name' => ['nullable', 'string', 'max:100'],
        ]);
        $email = Str::lower($data['email']);

        if ($tooMany = $this->throttle($this->verifyLimits($email, (string) $request->ip()))) {
            return $tooMany;
        }

        // Без device_name потрібна сесія (stateful-домен); інакше код не спалюємо.
        if (empty($data['device_name']) && ! $request->hasSession()) {
            return ApiError::response('device_name_required', 'Для входу без сесії вкажіть device_name', [], 422);
        }

        $error = DB::transaction(function () use ($email, $data) {
            $row = LoginCode::where('email', $email)->whereNull('consumed_at')
                ->latest('id')->lockForUpdate()->first();

            if ($row === null || $row->expires_at->isPast()) {
                return 'code_expired';
            }
            if (! hash_equals($row->code_hash, LoginCode::hash($data['code']))) {
                $row->attempts++;
                if ($row->attempts >= LoginCode::MAX_ATTEMPTS) {
                    $row->consumed_at = now();
                }
                $row->save();

                return $row->consumed_at ? 'code_expired' : 'invalid_code';
            }
            $row->update(['consumed_at' => now()]);

            return null;
        });

        if ($error === 'code_expired') {
            return ApiError::response('code_expired', 'Код прострочено або вже недійсний. Запитайте новий', [], 422);
        }
        if ($error === 'invalid_code') {
            return ApiError::response('invalid_code', 'Невірний код', [], 422);
        }

        $user = User::firstOrCreate(['email' => $email], ['name' => Str::before($email, '@')]);

        if (! empty($data['device_name'])) {
            return response()->json([
                'token' => $user->createToken($data['device_name'])->plainTextToken,
                'user' => $this->userPayload($user),
            ]);
        }

        Auth::guard('web')->login($user);
        $request->session()->regenerate();

        return response()->json(['user' => $this->userPayload($user)]);
    }

    public function logout(Request $request): Response
    {
        $token = $request->user()->currentAccessToken();
        if ($token instanceof PersonalAccessToken) {
            $token->delete();
        } else {
            Auth::guard('web')->logout();
            $request->session()->invalidate();
            $request->session()->regenerateToken();
        }

        return response()->noContent();
    }

    public function me(Request $request): JsonResponse
    {
        return response()->json($this->userPayload($request->user()));
    }

    /** @return array{id: int, email: string, name: string} */
    private function userPayload(User $user): array
    {
        return ['id' => $user->id, 'email' => $user->email, 'name' => $user->name];
    }
}

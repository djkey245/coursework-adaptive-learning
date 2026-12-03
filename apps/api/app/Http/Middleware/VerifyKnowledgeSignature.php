<?php

namespace App\Http\Middleware;

use App\Http\ApiError;
use Closure;
use Illuminate\Http\Request;
use Symfony\Component\HttpFoundation\Response;

/** Перевірка підпису вебхука Python: sha256=HMAC("{ts}.{rawBody}") і вікно ±300 с. */
class VerifyKnowledgeSignature
{
    private const WINDOW_SECONDS = 300;

    public function handle(Request $request, Closure $next): Response
    {
        $ts = $request->header('X-AL-Timestamp');
        $sig = $request->header('X-AL-Signature');
        $secret = (string) config('knowledge.webhook_secret');

        if ($secret === '' || ! is_string($ts) || ! is_string($sig) || ! preg_match('/^\d{1,12}$/', $ts)) {
            return $this->invalid();
        }

        $expected = 'sha256='.hash_hmac('sha256', $ts.'.'.$request->getContent(), $secret);

        if (! hash_equals($expected, $sig) || abs(time() - (int) $ts) > self::WINDOW_SECONDS) {
            return $this->invalid();
        }

        return $next($request);
    }

    private function invalid(): Response
    {
        return ApiError::response('invalid_signature', 'Невірний підпис вебхука', [], 401);
    }
}

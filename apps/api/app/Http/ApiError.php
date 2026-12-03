<?php

namespace App\Http;

use Illuminate\Http\JsonResponse;

/** Єдина форма помилки API: {code, message, details}. */
final class ApiError
{
    /**
     * @param  array<string, mixed>  $details
     */
    public static function response(string $code, string $message, array $details = [], int $status = 400): JsonResponse
    {
        return response()->json([
            'code' => $code,
            'message' => $message,
            // details завжди JSON-об'єкт, навіть порожній
            'details' => $details === [] ? new \stdClass : $details,
        ], $status);
    }
}

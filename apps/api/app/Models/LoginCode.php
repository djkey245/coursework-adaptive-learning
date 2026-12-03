<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;

/** Одноразовий код входу; у БД лише HMAC-хеш (ADR-0016). */
class LoginCode extends Model
{
    public const UPDATED_AT = null;

    public const MAX_ATTEMPTS = 5;

    public const TTL_MINUTES = 10;

    protected $fillable = ['email', 'code_hash', 'attempts', 'expires_at', 'consumed_at'];

    protected function casts(): array
    {
        return [
            'attempts' => 'integer',
            'expires_at' => 'datetime',
            'consumed_at' => 'datetime',
        ];
    }

    public static function hash(string $code): string
    {
        return hash_hmac('sha256', $code, config('app.key'));
    }
}

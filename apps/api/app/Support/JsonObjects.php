<?php

namespace App\Support;

/**
 * Python-об'єкти `{}` після json_decode(assoc) стають порожнім масивом і серіалізуються як `[]`.
 * Повертає порожні значення за вказаними ключами назад у `{}` (на будь-якій глибині).
 */
final class JsonObjects
{
    /** Ключі, значення яких у контракті Python — завжди об'єкт. */
    public const PROGRESS_KEYS = ['counts', 'eta', 'usd_by_step', 'tokens_by_step', 'details'];

    /**
     * @param  list<string>  $keys
     */
    public static function restore(mixed $data, array $keys = self::PROGRESS_KEYS): mixed
    {
        if (! is_array($data)) {
            return $data;
        }
        $out = [];
        foreach ($data as $key => $value) {
            $out[$key] = $value === [] && in_array($key, $keys, true)
                ? new \stdClass
                : self::restore($value, $keys);
        }

        return $out;
    }
}

<?php

namespace App\Learner;

use App\Models\LearnerPlan;

/** Тіла запитів до Python із плану учня, хеш входу роадмапу й публічний вигляд плану. */
final class PlanPayload
{
    /** @return array<string, mixed> */
    public static function base(LearnerPlan $p): array
    {
        return [
            'targets' => array_values($p->targets ?? []),
            'goal' => $p->goal,
            'purpose' => $p->purpose,
            'hours_per_week' => $p->hours_per_week,
            'deadline' => $p->deadline?->format('Y-m-d'),
            // Порожні overrides — JSON-об'єкт (усі поля Python мають значення за замовчуванням).
            'overrides' => ($p->overrides ?? []) === [] ? new \stdClass : $p->overrides,
            // Свідчення тесту рівня: лише відповіді, без питань.
            'quiz' => QuizState::from($p)->answers(),
            // Самооцінка й відомі розділи з онбордингу (ADR-0026).
            'self_level' => $p->self_level,
            'known_sections' => array_values($p->known_sections ?? []),
        ];
    }

    /** Тіло `/roadmap`: саме воно хешується. @return array<string, mixed> */
    public static function roadmapBody(LearnerPlan $p): array
    {
        return self::base($p) + ['render' => false];
    }

    public static function hash(LearnerPlan $p): string
    {
        $body = json_decode(json_encode(self::roadmapBody($p), JSON_THROW_ON_ERROR), true);
        // run_id у тіло Python не йде (він у URL), але інший запуск — інший роадмап.
        $body['run_id'] = $p->project->book->run_id;

        return hash('sha256', json_encode(self::normalize($body), JSON_THROW_ON_ERROR | JSON_UNESCAPED_UNICODE));
    }

    /** План для SPA: без roadmap, без correct_index і anchor. @return array<string, mixed> */
    public static function view(LearnerPlan $p): array
    {
        return [
            'goal' => $p->goal,
            'purpose' => $p->purpose,
            'hours_per_week' => $p->hours_per_week,
            'deadline' => $p->deadline?->format('Y-m-d'),
            'targets' => array_values($p->targets ?? []),
            'needs_clarification' => $p->needs_clarification,
            'self_level' => $p->self_level,
            'known_sections' => array_values($p->known_sections ?? []),
            'overrides' => ($p->overrides ?? []) === [] ? new \stdClass : $p->overrides,
            'quiz' => QuizState::from($p)->publicView(),
        ];
    }

    /** Відсортовані ключі; списки скалярів (id) — відсортовані; списки пар/об'єктів — за JSON. */
    private static function normalize(mixed $value): mixed
    {
        if (! is_array($value)) {
            return $value;
        }
        $value = array_map(self::normalize(...), $value);
        if (array_is_list($value)) {
            // Усі списки входу роадмапу — множини (history на роадмап не впливає порядком).
            usort($value, fn ($a, $b) => strcmp(json_encode($a), json_encode($b)));

            return $value;
        }
        ksort($value);

        return $value;
    }
}

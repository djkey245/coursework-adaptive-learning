<?php

namespace App\Learner;

use App\Models\LearnerPlan;

/**
 * Стан тесту рівня над масивом `learner_plans.quiz`.
 *
 * Питання зберігаються з `correct_index` і `anchor`; у `publicView` вони не потрапляють.
 * Пакет питань (`batch`) потрібен, щоб знати, скільки відповідей уже дано в останньому.
 */
final class QuizState
{
    /** Пакет малий, щоб кожен наступний ураховував свіжі відповіді (адаптивність). */
    public const BATCH_SIZE = 3;

    /** Скільки невідповіджених питань тримати в запасі: поки учень відповідає на 1–2, наступні вже готові. */
    public const MIN_AHEAD = 3;

    /** @param  array<string, mixed>  $data */
    private function __construct(private array $data) {}

    public static function from(LearnerPlan $p): self
    {
        return self::fromArray($p->quiz);
    }

    /** @param  array<string, mixed>|null  $data */
    public static function fromArray(?array $data): self
    {
        return new self(($data ?? []) + [
            'status' => 'idle', 'budget' => null, 'required' => null, 'extended' => 0, 'finished' => false, 'items' => [],
        ]);
    }

    /** @return array<string, mixed> */
    public function toArray(): array
    {
        return $this->data;
    }

    public function status(): string
    {
        return $this->data['status'];
    }

    public function budget(): ?int
    {
        return $this->data['budget'] === null ? null : (int) $this->data['budget'];
    }

    /** Скільки питань обов'язкові; для старих станів без цього поля — увесь бюджет. */
    public function required(): ?int
    {
        $required = $this->data['required'] ?? null;

        return $required === null ? $this->budget() : (int) $required;
    }

    public function setRequired(int $required): self
    {
        $this->data['required'] = $required;

        return $this;
    }

    public function extended(): int
    {
        return (int) $this->data['extended'];
    }

    public function finished(): bool
    {
        return (bool) $this->data['finished'];
    }

    /** @return array<int, array<string, mixed>> */
    public function items(): array
    {
        return array_values($this->data['items']);
    }

    public function setStatus(string $status): self
    {
        $this->data['status'] = $status;

        return $this;
    }

    public function setBudget(int $budget): self
    {
        $this->data['budget'] = $budget;

        return $this;
    }

    public function extend(int $by): self
    {
        $this->data['extended'] = $this->extended() + $by;

        return $this;
    }

    public function finish(): self
    {
        $this->data['finished'] = true;

        return $this;
    }

    /** Перше питання без відповіді. @return array<string, mixed>|null */
    public function current(): ?array
    {
        foreach ($this->items() as $item) {
            if ($item['choice'] === null) {
                return $item;
            }
        }

        return null;
    }

    /** Записує відповідь на поточне питання; null — `$itemId` не поточне невідповідане. */
    public function answer(string $itemId, int $choice): ?bool
    {
        $current = $this->current();
        if ($current === null || $current['id'] !== $itemId) {
            return null;
        }
        foreach ($this->data['items'] as $i => $item) {
            if ($item['id'] === $itemId) {
                $correct = $choice === $item['correct_index'];
                $this->data['items'][$i]['choice'] = $choice;
                $this->data['items'][$i]['correct'] = $correct;

                return $correct;
            }
        }

        return null;
    }

    /** Відкидає невідповідені питання (зміна цілі), відповіді лишаються. */
    public function dropUnanswered(): self
    {
        $this->data['items'] = array_values(array_filter($this->items(), fn ($i) => $i['choice'] !== null));

        return $this;
    }

    /**
     * Додає пакет питань Python. Відкидаються лише дублі невідповіджених питань (за якорем чи id):
     * Python навмисно повторює розділи, коли свіжі закінчились, а відповідені повтори — це нове свідчення.
     *
     * @param  array<int, array<string, mixed>>  $questions
     * @param  int|null  $limit  не більше стількох нових питань (решта пакета — запас на випадок дублів)
     * @return int скільки питань додано
     */
    public function append(array $questions, ?int $limit = null): int
    {
        $batch = $this->lastBatch() + 1;
        $open = array_filter($this->items(), fn ($i) => $i['choice'] === null);
        $anchors = array_column($open, 'anchor');
        $ids = array_column($this->items(), 'id');
        $added = 0;
        foreach ($questions as $q) {
            if ($limit !== null && $added >= $limit) {
                break;
            }
            if (in_array($q['anchor'], $anchors, true) || in_array($q['id'], $ids, true)) {
                continue;
            }
            $anchors[] = $q['anchor'];
            $ids[] = $q['id'];
            $this->data['items'][] = [
                'id' => $q['id'], 'anchor' => $q['anchor'], 'section' => $q['section'], 'stem' => $q['stem'],
                'options' => array_values($q['options']), 'correct_index' => $q['correct_index'], 'quote' => $q['quote'],
                'batch' => $batch, 'choice' => null, 'correct' => null,
            ];
            $added++;
        }

        return $added;
    }

    public function answeredCount(): int
    {
        return count(array_filter($this->items(), fn ($i) => $i['choice'] !== null));
    }

    public function unansweredCount(): int
    {
        return count($this->items()) - $this->answeredCount();
    }

    /** Чи пора замовляти пакет: у запасі менше `$minAhead` питань і бюджет (з продовженнями) не вичерпано. */
    public function needsBatch(int $minAhead = self::MIN_AHEAD, bool $processing = true): bool
    {
        if ($this->unansweredCount() >= $minAhead) {
            return false;
        }

        return $this->room($processing) > 0;
    }

    /**
     * Скільки ще питань можна додати; без бюджету (перший пакет) — повний пакет.
     *
     * Поки книга обробляється, межа — увесь бюджет (обов'язкові + додаткові). Коли книгу
     * оброблено, нових питань понад обов'язкові не замовляємо (ADR-0026).
     */
    public function room(bool $processing = true): int
    {
        $budget = $this->budget();
        if ($budget === null) {
            return self::BATCH_SIZE;
        }
        $limit = $processing ? $budget : min($budget, (int) $this->required());

        return max(0, $limit + $this->extended() - count($this->items()));
    }

    /** Чи пройдено обов'язкові питання: після цього тест можна завершити, коли книга готова. */
    public function requiredDone(): bool
    {
        $required = $this->required();

        return $required !== null && $this->answeredCount() >= $required;
    }

    /** Питання для Python: відповідені — з результатом. @return array<int, array{anchor: string, stem: string, correct: bool}> */
    public function history(): array
    {
        $out = [];
        foreach ($this->items() as $i) {
            if ($i['choice'] !== null) {
                $out[] = ['anchor' => $i['anchor'], 'stem' => $i['stem'], 'correct' => (bool) $i['correct']];
            }
        }

        return $out;
    }

    /** Свідчення для роадмапу. @return array<int, array{anchor: string, correct: bool}> */
    public function answers(): array
    {
        return array_map(
            fn ($h) => ['anchor' => $h['anchor'], 'correct' => $h['correct']],
            $this->history(),
        );
    }

    /** Вигляд для SPA: без `correct_index` і `anchor`. @return array<string, mixed> */
    public function publicView(): array
    {
        $answered = [];
        foreach ($this->items() as $i) {
            if ($i['choice'] !== null) {
                $answered[] = [
                    'id' => $i['id'], 'section' => $i['section'], 'stem' => $i['stem'], 'options' => $i['options'],
                    'choice' => $i['choice'], 'correct' => (bool) $i['correct'], 'quote' => $i['quote'],
                ];
            }
        }
        $current = $this->current();

        return [
            'status' => $this->status(),
            'budget' => $this->budget(),
            'required' => $this->required(),
            'extended' => $this->extended(),
            'finished' => $this->finished(),
            'answered' => $answered,
            'current' => $current === null ? null : [
                'id' => $current['id'], 'section' => $current['section'], 'stem' => $current['stem'], 'options' => $current['options'],
            ],
            'remaining_in_budget' => max(0, ($this->budget() ?? 0) + $this->extended() - count($answered)),
        ];
    }

    private function lastBatch(): int
    {
        return $this->items() === [] ? 0 : max(array_column($this->items(), 'batch'));
    }
}

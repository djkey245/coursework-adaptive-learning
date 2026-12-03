<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

/** План учня в проєкті: ціль, темп, цілі, «вже знаю», стан тесту рівня й кеш роадмапу. */
class LearnerPlan extends Model
{
    protected $fillable = [
        'project_id', 'goal', 'purpose', 'hours_per_week', 'deadline', 'targets',
        'needs_clarification', 'overrides', 'quiz', 'targets_stale', 'self_level', 'known_sections',
        'roadmap', 'roadmap_hash',
    ];

    protected function casts(): array
    {
        return [
            'hours_per_week' => 'float',
            'deadline' => 'date:Y-m-d',
            'targets' => 'array',
            'needs_clarification' => 'boolean',
            'overrides' => 'array',
            'quiz' => 'array',
            'targets_stale' => 'boolean',
            'known_sections' => 'array',
            'roadmap' => 'array',
        ];
    }

    public function project(): BelongsTo
    {
        return $this->belongsTo(Project::class);
    }

    /** Будь-яка зміна входу роадмапу робить кеш недійсним. */
    public function invalidateRoadmap(): void
    {
        $this->roadmap = null;
        $this->roadmap_hash = null;
    }
}

<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

/** Книга проєкту: посилання на запуск у Python і останній відомий прогрес. */
class ProjectBook extends Model
{
    use HasUuids;

    public $timestamps = false;

    protected $fillable = [
        'project_id', 'run_id', 'book_id', 'position', 'profile', 'p_humanities',
        'estimate', 'status', 'progress', 'progress_seq', 'progress_at',
    ];

    protected function casts(): array
    {
        return [
            'position' => 'integer',
            'p_humanities' => 'float',
            'estimate' => 'array',
            'progress' => 'array',
            'progress_seq' => 'integer',
            'progress_at' => 'datetime',
        ];
    }

    public function project(): BelongsTo
    {
        return $this->belongsTo(Project::class);
    }
}

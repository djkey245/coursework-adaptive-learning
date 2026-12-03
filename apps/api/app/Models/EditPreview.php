<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;

/** Пропозиція правки плану (overrides_after, targets_after) з обмеженим терміном життя. */
class EditPreview extends Model
{
    use HasUuids;

    public const TTL_MINUTES = 15;

    protected $fillable = ['project_id', 'payload', 'expires_at'];

    protected function casts(): array
    {
        return ['payload' => 'array', 'expires_at' => 'datetime'];
    }

    public function project(): BelongsTo
    {
        return $this->belongsTo(Project::class);
    }
}

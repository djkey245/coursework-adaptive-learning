<?php

namespace App\Models;

use Illuminate\Database\Eloquent\Concerns\HasUuids;
use Illuminate\Database\Eloquent\Model;
use Illuminate\Database\Eloquent\Relations\BelongsTo;
use Illuminate\Database\Eloquent\Relations\HasOne;
use Illuminate\Database\Eloquent\SoftDeletes;

/** Проєкт навчання; у курсовій містить рівно одну книгу. */
class Project extends Model
{
    use HasUuids, SoftDeletes;

    protected $fillable = ['user_id', 'title'];

    public function user(): BelongsTo
    {
        return $this->belongsTo(User::class);
    }

    public function plan(): HasOne
    {
        return $this->hasOne(LearnerPlan::class);
    }

    public function book(): HasOne
    {
        return $this->hasOne(ProjectBook::class);
    }
}

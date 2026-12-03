<?php

namespace App\Http\Resources;

use App\Models\Project;
use App\Support\JsonObjects;
use Illuminate\Http\Request;
use Illuminate\Http\Resources\Json\JsonResource;

/** @mixin Project */
class ProjectResource extends JsonResource
{
    /** Одиночний проєкт віддається без обгортки `data`. */
    public static $wrap = null;

    /** @return array<string, mixed> */
    public function toArray(Request $request): array
    {
        $book = $this->book;

        return [
            'id' => $this->id,
            'title' => $this->title,
            'created_at' => $this->created_at?->toIso8601String(),
            'updated_at' => $this->updated_at?->toIso8601String(),
            // Короткий зріз плану для картки «Продовжити».
            'plan' => [
                'goal' => $this->plan?->goal,
                'has_roadmap' => $this->plan?->roadmap !== null,
            ],
            'book' => [
                'run_id' => $book->run_id,
                'profile' => $book->profile,
                'p_humanities' => $book->p_humanities,
                'estimate' => JsonObjects::restore($book->estimate),
                'status' => $book->status,
                'progress' => JsonObjects::restore($book->progress),
            ],
        ];
    }
}

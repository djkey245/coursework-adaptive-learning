<?php

namespace App\Events;

use Illuminate\Broadcasting\PrivateChannel;
use Illuminate\Contracts\Broadcasting\ShouldBroadcast;
use Illuminate\Foundation\Events\Dispatchable;
use Illuminate\Queue\SerializesModels;

/** Стан тесту рівня для SPA: приватний канал projects.{id}, подія «quiz» (публічний вигляд, без correct_index). */
class QuizUpdated implements ShouldBroadcast
{
    use Dispatchable, SerializesModels;

    public string $connection = 'database';

    /** @param  array<string, mixed>  $view  QuizState::publicView() */
    public function __construct(public string $projectId, public array $view) {}

    /** @return array<int, PrivateChannel> */
    public function broadcastOn(): array
    {
        return [new PrivateChannel("projects.{$this->projectId}")];
    }

    public function broadcastAs(): string
    {
        return 'quiz';
    }

    /** @return array<string, mixed> */
    public function broadcastWith(): array
    {
        return $this->view;
    }
}

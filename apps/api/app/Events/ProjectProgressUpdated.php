<?php

namespace App\Events;

use App\Support\JsonObjects;
use Illuminate\Broadcasting\PrivateChannel;
use Illuminate\Contracts\Broadcasting\ShouldBroadcast;
use Illuminate\Foundation\Events\Dispatchable;
use Illuminate\Queue\SerializesModels;

/** Прогрес обробки книги проєкту для SPA: приватний канал projects.{id}, подія «progress». */
class ProjectProgressUpdated implements ShouldBroadcast
{
    use Dispatchable, SerializesModels;

    public string $connection = 'database';

    /**
     * @param  array<string, mixed>  $progress  повний RunProgress (counts, eta включно)
     */
    public function __construct(public string $projectId, public array $progress) {}

    /** @return array<int, PrivateChannel> */
    public function broadcastOn(): array
    {
        return [new PrivateChannel("projects.{$this->projectId}")];
    }

    public function broadcastAs(): string
    {
        return 'progress';
    }

    /** @return array<string, mixed> */
    public function broadcastWith(): array
    {
        return JsonObjects::restore($this->progress);
    }
}

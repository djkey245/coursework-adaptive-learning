<?php

use App\Models\Project;
use Illuminate\Support\Facades\Broadcast;
use Illuminate\Support\Str;

Broadcast::channel('App.Models.User.{id}', function ($user, $id) {
    return (string) $user->id === (string) $id;
});

// Прогрес книги: лише власник неудаленого проєкту (soft-deleted не знаходиться).
Broadcast::channel('projects.{projectId}', function ($user, string $projectId) {
    return Str::isUuid($projectId)
        && Project::where('id', $projectId)->where('user_id', $user->id)->exists();
});

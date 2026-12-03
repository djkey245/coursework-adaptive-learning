<?php

namespace App\Policies;

use App\Models\Project;
use App\Models\User;

class ProjectPolicy
{
    /** Чужий проєкт для контролера нічим не відрізняється від неіснуючого (404). */
    public function access(User $user, Project $project): bool
    {
        return $project->user_id === $user->id;
    }
}

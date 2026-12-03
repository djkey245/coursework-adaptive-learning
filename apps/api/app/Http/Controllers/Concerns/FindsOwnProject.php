<?php

namespace App\Http\Controllers\Concerns;

use App\Models\Project;
use Illuminate\Http\Request;
use Illuminate\Support\Facades\Gate;
use Symfony\Component\HttpKernel\Exception\NotFoundHttpException;

trait FindsOwnProject
{
    /** Чужий або видалений проєкт — 404. */
    private function find(Request $request, string $id): Project
    {
        $project = Project::with('book')->findOrFail($id);
        if (! Gate::forUser($request->user())->allows('access', $project)) {
            throw new NotFoundHttpException;
        }

        return $project;
    }
}

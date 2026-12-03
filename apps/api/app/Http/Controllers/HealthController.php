<?php

namespace App\Http\Controllers;

use App\Knowledge\KnowledgeClient;
use Illuminate\Http\JsonResponse;
use Illuminate\Support\Facades\DB;

class HealthController extends Controller
{
    public function __invoke(KnowledgeClient $knowledge): JsonResponse
    {
        try {
            DB::select('select 1');
            $db = true;
        } catch (\Throwable) {
            $db = false;
        }

        return response()->json([
            'app' => true,
            'db' => $db,
            'knowledge' => $knowledge->isHealthy((int) config('knowledge.health_timeout')),
        ]);
    }
}

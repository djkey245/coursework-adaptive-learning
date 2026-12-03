<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\DB;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('learner_plans', function (Blueprint $table) {
            // Стан тесту рівня (питання з correct_index, відповіді, бюджет): назовні лише через QuizState::publicView.
            $table->jsonb('quiz')->nullable();
            // Ціль задана, поки книга не готова: targets обчислюються при першому роадмапі.
            $table->boolean('targets_stale')->default(false);
            $table->dropColumn(['funnel_state', 'funnel_question']);
        });

        // Плани з наявною ціллю, що вже пройшли воронку, не мають застрягти на «тест триває».
        DB::table('learner_plans')->whereNotNull('goal')->update(['quiz' => json_encode([
            'status' => 'idle', 'budget' => null, 'extended' => 0, 'finished' => true, 'items' => [],
        ])]);
    }

    public function down(): void
    {
        Schema::table('learner_plans', function (Blueprint $table) {
            $table->dropColumn(['quiz', 'targets_stale']);
            $table->jsonb('funnel_state')->nullable();
            $table->jsonb('funnel_question')->nullable();
        });
    }
};

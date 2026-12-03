<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        // Один план учня на проєкт; Python стан учня не зберігає.
        Schema::create('learner_plans', function (Blueprint $table) {
            $table->id();
            $table->foreignUuid('project_id')->unique()->constrained('projects')->cascadeOnDelete();
            $table->text('goal')->nullable();
            $table->string('purpose')->nullable();
            $table->float('hours_per_week')->default(5);
            $table->date('deadline')->nullable();
            $table->jsonb('targets')->default('[]');
            $table->boolean('needs_clarification')->default(false);
            $table->jsonb('overrides')->default('{}');
            $table->jsonb('funnel_state')->nullable();
            // Містить correct_index: назовні не віддається.
            $table->jsonb('funnel_question')->nullable();
            $table->jsonb('roadmap')->nullable();
            $table->string('roadmap_hash')->nullable();
            $table->timestamps();
        });

        // Пропозиція правки від LLM; живе 15 хвилин.
        Schema::create('edit_previews', function (Blueprint $table) {
            $table->uuid('id')->primary();
            $table->foreignUuid('project_id')->constrained('projects')->cascadeOnDelete();
            $table->jsonb('payload');
            $table->timestamp('expires_at');
            $table->timestamps();
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('edit_previews');
        Schema::dropIfExists('learner_plans');
    }
};

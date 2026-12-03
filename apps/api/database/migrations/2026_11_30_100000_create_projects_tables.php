<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::create('projects', function (Blueprint $table) {
            $table->uuid('id')->primary();
            $table->foreignId('user_id')->constrained()->cascadeOnDelete();
            $table->string('title');
            $table->timestamps();
            $table->softDeletes();
        });

        // У курсовій проєкт містить рівно одну книгу (unique project_id); position — запас на майбутнє.
        Schema::create('project_books', function (Blueprint $table) {
            $table->uuid('id')->primary();
            $table->foreignUuid('project_id')->unique()->constrained('projects')->cascadeOnDelete();
            $table->uuid('run_id')->unique();
            $table->uuid('book_id');
            $table->unsignedInteger('position')->default(0);
            $table->string('profile');
            $table->float('p_humanities')->nullable();
            $table->jsonb('estimate');
            $table->string('status');
            $table->jsonb('progress');
            $table->bigInteger('progress_seq')->default(0);
            $table->timestamp('progress_at');
        });
    }

    public function down(): void
    {
        Schema::dropIfExists('project_books');
        Schema::dropIfExists('projects');
    }
};

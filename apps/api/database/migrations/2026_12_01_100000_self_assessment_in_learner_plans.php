<?php

use Illuminate\Database\Migrations\Migration;
use Illuminate\Database\Schema\Blueprint;
use Illuminate\Support\Facades\Schema;

return new class extends Migration
{
    public function up(): void
    {
        Schema::table('learner_plans', function (Blueprint $table) {
            // Самооцінка з онбордингу (novice|some|confident) і розділи, які учень назвав відомими:
            // якорі змісту книги, Python перетворює їх на теми (ADR-0026).
            $table->string('self_level')->nullable();
            $table->jsonb('known_sections')->nullable();
        });
    }

    public function down(): void
    {
        Schema::table('learner_plans', function (Blueprint $table) {
            $table->dropColumn(['self_level', 'known_sections']);
        });
    }
};

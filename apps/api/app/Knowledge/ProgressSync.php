<?php

namespace App\Knowledge;

use App\Models\ProjectBook;
use Illuminate\Support\Facades\DB;

/** Застосування прогресу Python до книги проєкту; старіший seq ігнорується. */
class ProgressSync
{
    /**
     * Атомарно: UPDATE ... WHERE progress_seq < seq. Повертає, чи рядок оновлено.
     *
     * @param  array<string, mixed>  $progress  RunProgress з Python
     */
    public function apply(ProjectBook $pb, array $progress): bool
    {
        $seq = (int) ($progress['seq'] ?? 0);
        $now = now();

        $updated = DB::table('project_books')
            ->where('id', $pb->id)
            ->where('progress_seq', '<', $seq)
            ->update([
                'progress' => json_encode($progress, JSON_UNESCAPED_UNICODE),
                'status' => (string) ($progress['status'] ?? $pb->status),
                'progress_seq' => $seq,
                'progress_at' => $now,
            ]);

        if ($updated > 0) {
            $pb->refresh();
        }

        return $updated > 0;
    }

    /** Лише оновлює `progress_at`, щоб наступний GET не ходив до Python до кінця вікна свіжості. */
    public function touch(ProjectBook $pb): void
    {
        DB::table('project_books')->where('id', $pb->id)->update(['progress_at' => now()]);
    }
}

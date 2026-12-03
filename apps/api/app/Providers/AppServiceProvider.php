<?php

namespace App\Providers;

use App\Knowledge\KnowledgeClient;
use Illuminate\Support\ServiceProvider;

class AppServiceProvider extends ServiceProvider
{
    /**
     * Register any application services.
     */
    public function register(): void
    {
        $this->app->singleton(KnowledgeClient::class, fn () => new KnowledgeClient(
            (string) config('knowledge.url'),
            config('knowledge.token'),
            (int) config('knowledge.timeout'),
            (int) config('knowledge.upload_timeout'),
            (int) config('knowledge.llm_timeout'),
        ));
    }

    /**
     * Bootstrap any application services.
     */
    public function boot(): void
    {
        //
    }
}

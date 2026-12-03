<?php

return [
    // Базова адреса Python knowledge-сервісу (внутрішня мережа).
    'url' => env('AL_KNOWLEDGE_URL', 'http://127.0.0.1:8100'),

    // Bearer-токен Laravel → Python.
    'token' => env('AL_SERVICE_TOKEN'),

    // Секрет підпису вебхука Python → Laravel.
    'webhook_secret' => env('AL_WEBHOOK_SECRET'),

    // Тайм-аути, секунди.
    'timeout' => 30,
    'upload_timeout' => 120,
    // Виклики, що чекають на модель (цілі, воронка, роадмап, правки).
    'llm_timeout' => (int) env('AL_KNOWLEDGE_LLM_TIMEOUT', 90),
    'health_timeout' => 3,
];

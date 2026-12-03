<?php

namespace App\Knowledge;

use RuntimeException;

/**
 * Помилка Python knowledge-сервісу у формі {code, message, details}
 * або збій зв'язку з ним (knowledge_unavailable, 503).
 */
class KnowledgeException extends RuntimeException
{
    /**
     * @param  array<string, mixed>  $details
     */
    public function __construct(
        public readonly string $errorCode,
        string $message,
        public readonly array $details = [],
        public readonly int $status = 502,
    ) {
        parent::__construct($message, $status);
    }
}

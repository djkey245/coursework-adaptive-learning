<?php

namespace App\Mail;

use App\Models\LoginCode;
use Illuminate\Mail\Mailable;
use Illuminate\Mail\Mailables\Content;
use Illuminate\Mail\Mailables\Envelope;

class LoginCodeMail extends Mailable
{
    public function __construct(public string $code) {}

    public function envelope(): Envelope
    {
        return new Envelope(subject: "Код входу: {$this->code}");
    }

    public function content(): Content
    {
        return new Content(view: 'mail.login-code', with: [
            'code' => $this->code,
            'minutes' => LoginCode::TTL_MINUTES,
        ]);
    }
}

<?php

use App\Models\Project;
use App\Models\User;
use Illuminate\Foundation\Testing\RefreshDatabase;
use Illuminate\Support\Facades\Broadcast;
use Laravel\Sanctum\Sanctum;

uses(RefreshDatabase::class);

beforeEach(function () {
    config([
        'broadcasting.default' => 'reverb',
        'broadcasting.connections.reverb.key' => 'k',
        'broadcasting.connections.reverb.secret' => 's',
        'broadcasting.connections.reverb.app_id' => '1',
    ]);
    // Тести працюють з null-драйвером; канали реєструємо заново на reverb-драйвері.
    Broadcast::purge();
    require base_path('routes/channels.php');
});

function authChannel(string $name)
{
    return test()->postJson('/broadcasting/auth', ['socket_id' => '123.456', 'channel_name' => $name]);
}

it('channel_auth_owner_ok_other_403', function () {
    $owner = User::factory()->create();
    $other = User::factory()->create();
    $project = Project::create(['user_id' => $owner->id, 'title' => 'Книга']);

    Sanctum::actingAs($owner);
    authChannel('private-projects.'.$project->id)->assertOk()->assertJsonStructure(['auth']);

    Sanctum::actingAs($other);
    authChannel('private-projects.'.$project->id)->assertForbidden();
});

it('channel_auth_denies_deleted_project', function () {
    $owner = User::factory()->create();
    $project = Project::create(['user_id' => $owner->id, 'title' => 'Книга']);
    $project->delete();

    Sanctum::actingAs($owner);
    authChannel('private-projects.'.$project->id)->assertForbidden();
});

it('channel_auth_denies_malformed_id', function () {
    Sanctum::actingAs(User::factory()->create());
    authChannel('private-projects.not-a-uuid')->assertForbidden();
});

it('channel_auth_requires_authentication', function () {
    authChannel('private-projects.'.fake()->uuid())->assertUnauthorized();
});

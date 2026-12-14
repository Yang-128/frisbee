# Provider Configuration Management

## Provider management

Open Provider Manager from the chat provider dropdown.

- My providers: manage existing connections, credentials,
  models, availability, and configuration files.
- Discover providers: rank and compare providers, then add
  supported connections.

Both tabs share the same provider configuration backend.

Supported settings:
- Automatic: use normal provider availability behavior.
- Enabled: include the provider in the picker.
- Disabled: prevent model discovery and new provider execution.
- Removed: hide and disable the provider until restored.
- Display name: optional local label.

Removing a provider does not delete its stored credentials.

### Meta Model API

Meta is available as a direct OpenAI-compatible provider using
`https://api.meta.ai/v1`. Configure `META_API_KEY` in the
environment (`MODEL_API_KEY` is the official Meta quickstart name;
`META_API_KEY` is also accepted), or add a session/Keychain credential
through Provider Manager. The model catalog is queried from the authenticated provider;
the default model is `muse-ember-1.1`.

Muse Ember 1.1 and 1.0, Muse Wonder 1.0, and Muse Spark 1.3 expose
the documented reasoning-effort controls. The application offers those
controls only for these exact Meta model IDs or when another provider's
live catalog explicitly advertises the supported values. Other model
names and aliases are not assumed to accept the same parameters.

## Reasoning effort

The composer shows a **Reasoning** selector only when the active
provider/model advertises or has an explicitly verified manual
reasoning capability.

- **Auto** (default): choose an effort from the task's complexity.
- **Manual**: retain the selected supported effort for that exact
  provider/model and use it for generation, overriding Auto.
- Changing providers or models does not transfer a manual setting to
  a different model. Preferences are stored per provider/model.
- Unsupported models receive no reasoning-specific request parameter.
  Model names and display labels alone are never treated as proof of
  provider compatibility.

For these Meta reasoning models, the documented manual levels are
`minimal`, `low`, `medium`, `high`, `xhigh`, and `max`.
The API does not accept `none` for these models. Auto uses minimal
for greetings, low for simple requests, medium for ordinary work,
and higher effort only when the request warrants it. Auto does not
select max.

OpenRouter models may expose their own supported effort values through
the live model catalog. Only those advertised values are displayed;
mandatory-reasoning models do not offer a reasoning-off option.

## Import and export

Use **Export settings** in Provider Manager to download a versioned
app configuration bundle as JSON. Version 4 uses named sections for
`providers`, `preferences`, and `workflows`. Provider-only bundle
versions 1 and 2, and full version 3 bundles, remain accepted by the
import API.

The import preview lists provider and preference changes and saved
workflows that will be added, updated, or removed. Import replaces
each included section; omitted providers return to their defaults.
Version 4 carries response-detail preferences, per-provider/model
reasoning-effort preferences, and validated saved workflow definitions,
but not workflow runs or conversation history. Version 3 preferences
are migrated with an empty reasoning preference map. Provider-only
v1/v2 imports leave preferences and workflows unchanged.

The bundle rejects unknown sections and fields so unsupported or
secret-bearing data cannot be silently imported. An import is rejected
if any included configuration changes after preview.

API endpoints and credentials cannot be imported through
the configuration schema. Stored API keys are not exported.
Do not enter sensitive information in display labels.

Response detail is a versioned preference with concise, balanced, and
detailed options. It changes answer length, not accuracy or approval
requirements. Reasoning effort is an independent model-specific
preference; it changes inference effort, not the response-detail setting
or external-action approval requirements.

Saved workflows reference currently discovered, workflow-supported app
capabilities; missing or unsupported capability references are rejected
rather than imported as inert actions. Workflow runs use the normal chat
approval flow and are not portable.

Imports validate every included section before writing. Preferences
and workflow definitions are committed together in SQLite; provider
configuration is written atomically. Failed writes preserve the
previous configuration, preferences, and workflow definitions.

The configuration file is saved atomically with owner-only
permissions and is excluded from Git.

## Legacy tool settings

The SQLite `tool_settings` table and its storage helpers are not
included in portable configuration. These records are currently
inert: there is no active settings UI or API that writes them, tool
discovery reports tools as enabled, and chat execution uses discovered
tool definitions without reading the saved flags. The capability
tests explicitly preserve this behavior for legacy disabled rows.

The storage helpers also accept arbitrary tool names, while discovered
MCP tools depend on the destination's connected servers. Exporting
these rows would transfer unvalidated names and settings that do not
currently change behavior. They can become portable once tool
enablement is an active, validated preference with stable supported
tool identifiers.

## Persistent credentials

On macOS, users may explicitly remember an API key in Keychain.

Credential priority:
1. Temporary session credential.
2. Saved macOS Keychain credential.
3. Existing environment credential.

Session credentials remain the default unless persistence
is explicitly selected.

Removing the active credential exposes the next available
credential source. Environment credentials remain unchanged.

## Security and compatibility

- Configuration mutations require local, same-origin access.
- Disabled providers are blocked at the backend client layer.
- Credential storage is separate from provider configuration.
- Native Keychain storage has been verified across processes.
- No existing API credentials were modified during testing.
- Arbitrary provider endpoints are not accepted.
- Keychain persistence is currently macOS-only.
- Reasoning parameters are sent only for explicitly supported models.
- Provider error logs omit prompt content, response bodies, and secrets.

## Recovery

If provider configuration becomes unreadable, stop the server,
back up provider_configuration.json, remove it from the runtime
data directory, and restart the server to restore default settings.

This does not remove saved credentials.

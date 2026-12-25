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

Removing a built-in provider from the picker does not delete its stored credentials.

## ModelScope

ModelScope API-Inference is available as a built-in provider in Provider Manager. Connect a ModelScope Access Token; Frisbee validates it against the OpenAI-compatible `/v1/models` endpoint and uses `https://api-inference.modelscope.cn/v1` for Chat Completions. The current account-visible model list is loaded from that endpoint. ModelScope is displayed as an **available model catalog**, not a free catalog: model-level charges, free quotas, and access eligibility can vary. The default model is `Qwen/Qwen4-35B-A3B`; select another listed model when needed.

## Custom API connections

Use **Custom API connections** in the **My providers** panel to register a
third-party API independently of the curated provider directory. This is the
universal escape hatch for compatible services that are not listed in
**Discover providers**.

The current adapter contract supports OpenAI-compatible Chat Completions
services. A custom connection records:
- Display name and public HTTPS API base URL.
- Explicit model IDs and a default model ID.
- Whether those models support tool calling and image input.
- Enabled/disabled state.

The endpoint must be HTTPS, use a public hostname, and contain no URL
credentials, query string, fragment, or dot-segment path traversal. Literal
private, loopback, link-local, and reserved IP addresses are rejected.
Credentialed requests do not follow redirects and do not inherit environment
proxy configuration. Custom profiles are not obtained from or controlled by
the provider directory.

Model IDs are supplied by the user rather than guessed from a provider name.
A custom model is labelled **configured**, never **free**. Model availability,
pricing, rate limits, and capability claims remain the responsibility of the
API service and the profile owner. Capability checkboxes are user assertions,
not a verified capability registry.

Credentials remain separate from endpoint/model metadata and use the normal
session, optional macOS Keychain, and environment credential mechanisms.
New custom connections use a temporary session credential by default. The
existing provider API-key dialog can replace a key or explicitly save it in
Keychain when available. Checking **Save an unverified credential without
calling the endpoint** skips automatic authentication and marks the credential
unverified.

Changing a custom endpoint removes its existing credential so the old key is
not silently reused against a different host. Removing a custom connection
also removes its session/Keychain credential. Custom endpoint and model
metadata are stored locally in an owner-only configuration file. API keys are
never stored in that metadata file or included in status responses.

## Import and export

Use **Export settings** in Provider Manager to download a versioned
app configuration bundle as JSON. Version 3 uses named sections for
`providers`, `preferences`, and `workflows`. Provider-only bundle
versions 1 and 2 remain accepted by the import API.

The import preview lists provider and preference changes and saved
workflows that will be added, updated, or removed. Import replaces
each included section; omitted providers return to their defaults.
Version 3 carries the response-detail preference and validated saved
workflow definitions, but not workflow runs or conversation history.
Provider-only v1/v2 imports leave preferences and workflows unchanged.
The bundle rejects unknown sections and fields so unsupported or
secret-bearing data cannot be silently imported. An import is rejected
if any included configuration changes after preview.

API endpoints and credentials cannot be imported through
the configuration schema. Stored API keys are not exported.
Do not enter sensitive information in display labels.

Response detail is a versioned preference with concise, balanced, and
detailed options. It changes answer length, not accuracy or approval
requirements. Saved workflows reference currently discovered,
workflow-supported app capabilities; missing or unsupported capability
references are rejected rather than imported as inert actions. Workflow
runs use the normal chat approval flow and are not portable.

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
- Custom endpoints are user-entered, HTTPS-only, and restricted to the
  OpenAI-compatible Chat Completions protocol; the adapter does not claim
  support for arbitrary vendor-specific request formats.
- DNS names are not resolved during configuration. Do not point a custom
  hostname at an untrusted or private service; credentialed requests still
  rely on the user's DNS/network trust.
- Keychain persistence is currently macOS-only.

## Recovery

If provider configuration becomes unreadable, stop the server,
back up provider_configuration.json, remove it from the runtime
data directory, and restart the server to restore default settings.

This does not remove saved credentials.

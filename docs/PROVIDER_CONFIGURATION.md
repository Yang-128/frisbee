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
services only. At the guarded SDK boundary, the supported dispatch surface is
limited to `chat.completions.create`, `chat.completions.with_raw_response.create`,
and `chat.completions.with_streaming_response.create`. Unsupported resource
namespaces (including Responses, embeddings, files, Realtime, audio, images,
assistants, vector stores, and batches) are rejected before their SDK callback
can issue an authenticated HTTP request. Root-level `with_options` is retained
only for `timeout` and `max_retries`; client cleanup remains available.

Every dispatch is bound to the model selected in its immutable execution
snapshot. Both the snapshot-selected value and the supplied `model` argument
must be non-empty exact built-in Python `str` values, and the snapshot must
mark the model as configured. Missing, empty, mismatched, non-string, and
`str`-subclass values are rejected before authorization, lease admission, SDK
callback invocation, or HTTP dispatch. The same validation applies to
positional arguments where the pinned SDK method supports them, derived
clients, and raw/streaming response modes. Values are never coerced or
normalized.

A custom connection records:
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

Changing a custom endpoint invalidates its existing session and Keychain
credentials so an old key is not silently reused against a different host.
Credential validation performs remote authentication under a per-profile
execution lease, without holding the registry lock or an exclusive mutation
lease. The captured profile ID, endpoint and generation are rechecked under
the registry lock after lease admission; the lock is released before the
validation request. This prevents endpoint/profile mutation from committing
while a candidate credential is being tested. Before saving, Frisbee acquires
the per-profile exclusive mutation lease, then the registry lock, and rechecks
the profile ID, endpoint, and credential-generation token. Endpoint changes,
deletion, credential replacement, and disconnection participate in that same
gate. A mutation waits for active provider dispatches and protected tool or
proposal operations to finish; new dispatches wait behind an admitted writer.
Both directions use bounded waits. The update first snapshots the exact
credential state, then invalidates the credential and atomically replaces the
registry. If registry persistence fails, the prior endpoint and credential
state are restored without advancing the generation. Inference requests hold
a per-profile execution lease from final snapshot authorization through the
SDK callback, preventing a mutation from committing in the authorization-to-
dispatch gap. Deletion follows the same compensating transaction: a failed
registry commit restores the prior credential. If Keychain rollback itself
cannot be confirmed, the API reports a storage failure and requires the
connection to be revalidated before use.
Custom endpoint and model metadata are stored locally in an owner-only
configuration file. API keys are never stored in that metadata file or
included in status responses.

### Custom SDK response boundary

Custom API execution uses the pinned OpenAI Python SDK 3.51.0. The supported
response contract is intentionally narrower than the SDK: detached response
models and normal text streams are supported; raw-response mode exposes only
copied headers, status code, request ID and a protected parser. The parser
rejects HTTPX request/response targets before invoking the SDK.

The facade owns the response context and execution lease only until a
terminal operation. Stream exhaustion, iteration failure, early close,
explicit close, context exit, and failed context entry detach the SDK response
and deferred context-manager references after the SDK close contract has run.
Active synchronous and asynchronous iterator generators are weakly tracked;
terminal cleanup closes suspended iterators so their frames release SDK
references. An iterator already running during concurrent context termination
is not force-closed mid-call; it rechecks context authorization after the
in-flight SDK read returns and terminates before exposing another item. Cleanup
is one-shot and synchronized; cleanup failures cannot replace an already
propagating application exception. A parse callable retains only the
application facade, not a bound SDK response method. Rejected parse targets
and parse failures inside an entered response context do not prematurely
close the parent response or release its lease. Parsed streams created inside
an entered response context borrow its lease: child completion or parent
context exit terminally closes and detaches both the child's SDK resource and
deferred context-manager reference without releasing the parent's lease.
Parent context exit invalidates every still-live borrowed child. Retaining a
parser or stream facade after termination does not retain the SDK response,
request, transport, or callback through that facade.

Binary file-content wrappers, cursor pages/pagination, Realtime WebSocket
managers, unknown SDK helper objects and async SDK awaitables are not exposed.
Those operations fail closed rather than returning an SDK object that may hold
the original client or transport. The SDK's asynchronous deferred response
manager is rejected and its un-awaited request coroutine is closed before
context entry, so it cannot dispatch through a separate async transport.
`with_options(timeout=..., max_retries=...)` remains supported; replacing
credentials, endpoints, HTTP clients, headers or transports is not.

This guard is an application-layer control for callers that use the supported
application interface. It is not process isolation: arbitrary Python code in
the backend interpreter can bypass Python attribute filters and recover
same-process objects through low-level introspection. Do not treat a custom
API connection as a sandbox for untrusted Python extensions.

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

- Configuration mutations require local access and a strict same-origin
  Origin header. Read-only same-origin browser GET requests may omit Origin
  only when Fetch Metadata explicitly reports `same-origin`; loopback client
  and local-host restrictions remain mandatory.
- Disabled providers are blocked at the backend client layer.
- Credential storage is separate from provider configuration.
- Native Keychain storage has been verified across processes.
- No existing API credentials were modified during testing.
- Custom endpoints are user-entered, HTTPS-only, and restricted to the
  OpenAI-compatible Chat Completions protocol; the adapter does not claim
  support for arbitrary vendor-specific request formats.
- Every credentialed custom request uses a connection-boundary DNS transport:
  all A/AAAA answers are validated, mixed public/restricted answers fail
  closed, and only a validated numeric address is passed to the TCP backend.
  HTTPcore retains the original hostname for TLS verification and SNI. DNS
  rebinding, redirects, environment proxies, and unchecked connection retries
  cannot bypass this destination validation.
- Hostname and IP literals are normalized; loopback, private, link-local,
  reserved, multicast, unspecified, and non-global destinations are rejected.
  Configuration-time URL validation is supplemental and is not the DNS
  security boundary.
- Model capabilities are selected-model-specific. Successful provider
  catalogs are cached briefly with bounded expiry and credential-scoped keys.
  After the 90-second fresh interval, a successful catalog may be retained for
  up to 15 additional minutes solely for text-only stale-if-error availability.
  Transient non-ModelScope metadata failures can therefore leave a previously
  catalogued or safely configured model text-usable, but tool and image
  capabilities remain false.
  A successful authoritative catalog omission still rejects the model.
  ModelScope authentication and account-catalog errors remain explicit.
  Custom profile flags are local user assertions; unknown capabilities default
  to unsupported.
- ModelScope catalogs represent models available to the authenticated account,
  not a universally free catalog. Discovery failures are surfaced separately
  from a valid empty catalog. Pagination is followed only when the
  OpenAI-compatible response advertises more pages and exposes a page iterator;
  without paging metadata, the returned `/v1/models` list is treated as the
  complete account catalog. ModelScope image registry references:
  https://modelscope.cn/models/Qwen/Qwen4-35B-A3B,
  https://modelscope.cn/models/Qwen/Qwen3.8-27B, and the text-only
  https://www.modelscope.cn/models/Qwen/Qwen3.8-2.4T-A95B.
- Keychain persistence is currently macOS-only.

## Recovery

If provider configuration becomes unreadable, stop the server,
back up provider_configuration.json, remove it from the runtime
data directory, and restart the server to restore default settings.

This does not remove saved credentials.

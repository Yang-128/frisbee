# Architecture

## Overview

My AI Agent consists of a Python FastAPI backend, a browser frontend, SQLite persistence, an MCP tool server, and an optional Tauri desktop shell.

    Browser UI (static/)
          |
          | HTTP and streamed responses
          v
    FastAPI application (app.py)
          |
          +--- Chat router (chat.py)
          |      +--- Providers (providers.py)
          |      +--- Tool dispatch (tools.py)
          |      +--- Approval modules
          |      +--- Storage (storage.py)
          |
          +--- Google integrations
          +--- File/document browsing
          +--- Usage and tool APIs
          |
          v
    SQLite persistence

    Tool dispatch -> MCP client -> stdio -> MCP server
                                            +-- Google APIs
                                            +-- Filesystem/system tools
                                            +-- Conversation search
                                            +-- Web search/fetch

## Component responsibilities

| Component | Responsibility |
|---|---|
| `static/` | Browser interface, styling, icons, manifest and service-worker asset |
| `app.py` | FastAPI application, REST endpoints, static hosting, file browsing and integration endpoints |
| `chat.py` | Chat validation, provider streaming, tool orchestration and message persistence |
| `providers.py` | Provider clients and model selection |

| `tools.py` | Combines built-in and MCP tool definitions and dispatches calls |
| `mcp_client.py` | Communicates with the MCP server over stdio |
| `mcp_server.py` | Implements MCP tools |
| `storage.py` | SQLite schema and conversation/usage persistence |
| `calendar_approval.py` | Pending Calendar action lifecycle |
| `gmail_approval.py` | Pending Gmail message lifecycle |
| `google_integrations.py` | Google OAuth and Calendar, Tasks and Gmail operations |
| `web_search.py` | Web search and webpage retrieval |
| `runtime.py` | Resource, environment and application-data paths |
| `backend_launcher.py` | Packaged backend and MCP server entry point |
| `src-tauri/` | Desktop lifecycle, configuration, capabilities and icons |
| `dist/backend` | Tracked packaged backend executable |

### Custom API execution lifecycle

Custom API chat turns capture one frozen execution snapshot containing the profile ID and name, in-process profile generation, endpoint, credential, selected model, model availability and declared tool/image capabilities. Snapshot and client construction use the registry lock only for local state and release it before any request. A separate per-profile lifecycle gate admits execution leases and exclusive mutation leases. Dispatch admission and snapshot revalidation occur under one execution lease; that lease remains active through the actual SDK callback, and any protected tool execution or pending-approval persistence. An exclusive mutation waits for admitted executions to finish and prevents new admissions until its transaction commits or rolls back. Waiting mutations take priority over new executions, and both admission directions have finite deadlines. The lifecycle condition mutex is held only to update lease/owner counters; it is never held, and the registry lock is never held, during upstream network I/O.

The lock order is lifecycle admission before registry lock. No code may wait for lifecycle admission while holding the registry lock. A registry helper nested inside an API transaction may briefly reacquire the condition mutex to increment the current mutation owner's re-entrant depth; that same-owner path never waits, and the condition mutex is never held while waiting for the registry lock. Direct registry create/update/delete functions participate in the gate themselves; API routes acquire the same re-entrant mutation lease around the complete credential-plus-profile transaction so session and Keychain changes cannot bypass it. Custom credential validation holds a read-side execution lease through its remote authentication request, after a local profile ID/endpoint/generation recheck; the registry lock is released during that request. Credential-only connect/reconnect and disconnect then acquire the exclusive mutation lease and advance the same profile generation only after their credential transaction succeeds. Registry profile generations advance only after the atomic registry file replacement succeeds; failed writes and completed rollbacks do not report a successful revision. Endpoint changes invalidate the previous credential inside the exclusive mutation lease.

The guarded OpenAI SDK proxy recursively wraps resource groups and callable methods, including `chat.completions.create`, `chat.completions.with_raw_response.create`, streaming-response facades, and clients derived with `with_options()`. Non-streaming dispatch leases end when the SDK callback returns; streaming leases remain active until the stream is consumed, closed, or its response context exits, even when consumption occurs on a different worker thread. A response context uses an explicit entry-in-progress state: the SDK manager's `__enter__` or `__aenter__` runs without the lifecycle lock, and the returned SDK resource is published atomically only after entry completes. Concurrent exit, direct terminal cleanup, and lease transfer are rejected while entry is in progress; callers must wait for entry to finish before exiting. If a parent invalidates a borrowed child during the child's entry, invalidation is recorded and terminal cleanup is deferred until the child can reject publication and detach its SDK resource. A response-context exit first marks borrowed parsing and child use invalid under the facade lifecycle lock, while retaining the parent lease until the SDK context manager's `__exit__` or `__aexit__` has completed. Parser completion, borrowed-child registration, and lease transfer use that same lock and fail closed once exit begins; terminal cleanup then detaches the parent context manager and invalidates every registered child. A stale snapshot fails closed before the callback when mutation wins admission; when dispatch wins, mutation cannot commit until the callback or stream lifecycle completes. Provider responses are revalidated before model output is used. Every model-triggered tool call and every chat-created Calendar, Google Task or Gmail proposal persists or executes inside an execution lease. Locally inferred preflight proposals use the same boundary. A stale turn cannot persist a new proposal or execute a tool. Built-in providers retain their existing catalog and client-resolution path.

Custom API capability declarations are conservative: omitted `supports_tools` and `supports_image` values are both false. Legacy saved records that omit either field load with that capability disabled; explicit saved true/false declarations remain intact.

The custom SDK proxy is not a process boundary. It restricts the supported application-level resource and result interface, rejects client-bearing SDK return categories, sanitizes response-bearing exceptions, and holds leases across deferred/streaming I/O. Python-level reflection can still recover objects held by the proxy if a caller can execute arbitrary Python in the same interpreter. Untrusted code must not be granted that capability; a deployment requiring hostile same-process isolation must move provider execution into a separately sandboxed process/service. The current adapter uses synchronous `OpenAI`; async SDK awaitables are rejected before their deferred request can be awaited.

## Runtime modes

### Web development

`scripts/start-web.sh` starts the web application. Tauri development configuration also starts Uvicorn through `beforeDevCommand`.

### Packaged desktop

`src-tauri/src/lib.rs` manages the backend child process. `src-tauri/tauri.conf.json` packages `dist/backend` as a resource. `backend_launcher.py` starts FastAPI or the MCP server according to its arguments.

`runtime.py` distinguishes source and frozen execution. In frozen mode, the default data directory is under the user's Application Support directory unless `MY_AI_AGENT_DATA_DIR` overrides it.

## Persistence

`storage.py` manages SQLite persistence. The database path is resolved by `runtime.py` and is not necessarily inside the repository.

Calendar and Gmail pending actions are managed by their respective approval modules.


### Bounded message-body reads

`storage.py` maintains `messages.content_bytes`, a BLOB mirror of each TEXT `messages.content` value. SQLite triggers maintain the mirror on inserts and content updates; startup backfills the mirror for legacy TEXT rows without rebuilding the `messages` table. Readers first inspect only row identifiers and storage classes, then validate the mirror through SQLite's incremental BLOB handle in reads of at most 8,192 bytes. Strict incremental UTF-8 decoding completes before an admitted full body is selected. Legacy BLOB values, missing mirrors, malformed UTF-8 and unsupported database encodings fail closed. The title migrations read no more than a 512-byte mirror prefix. Incremental BLOB handles are exposed by Python 3.11 and later with SQLite 3.6.11 or newer; older runtimes fail closed rather than reverting to CAST/substr reads.

`chat.py` reserves a retry conversation after revalidating the full transcript, attachment snapshot, latest user-message identity and maximum message ID in a `BEGIN IMMEDIATE` transaction. Database triggers reject message insert, update, delete and conversation deletion while the reservation is active. The reservation remains held through the provider/tool loop. On successful or failed completion, the assistant response is inserted and the reservation is deleted in one `BEGIN IMMEDIATE` transaction; SQLite's write lock prevents a newer user turn from interleaving between those operations. Retry responses must contain non-whitespace final user-visible content, or an application-generated approval/digest response; an empty provider result becomes an explicit failed execution whose error assistant message is persisted through the same atomic completion path. Tool-call-only intermediate responses continue through the tool loop and are not evaluated as final output. After retry persistence and usage/workflow finalization, the execution is marked completed (or waiting for approval) before response chunks are yielded, so a client disconnect during delivery does not leave a committed retry marked as running. Pre-stream setup failures release the reservation explicitly, while the generator finalizer and response background task provide idempotent cleanup on streaming termination. It is owned by the server-process instance, does not expire while that process is alive, and is renewed/verified before each provider dispatch. Startup removes reservations left by prior server processes. This strategy requires one application process per shared SQLite database; multiple independent worker processes must not share it because each process has a separate reservation owner identity.

## Security boundaries

- Google API access depends on configured OAuth credentials and tokens.
- Calendar mutations and Gmail sending use application approval workflows.
- Filesystem tools expose local capabilities; review access boundaries before changing them.
- Never commit `.env`, OAuth tokens, databases, pending-action files or user data.

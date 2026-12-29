# Data Flow

## Chat request

1. `static/app.js` collects the message, provider, model, selected tools and optional image attachments.
2. The frontend validates image/model compatibility and converts images to data URLs.
3. The optional `POST /api/ai-decide-extensions` endpoint can recommend tools from the current message and recent conversation. At this revision, the built-in `static/app.js` does not call this endpoint; it sends messages directly to `POST /api/chat`. For extension assessment, an explicitly project-associated conversation requires `project_key="frisbee"`. The endpoint selects only matching project messages from one SQLite snapshot and rejects an unscoped read when any project-associated message exists. Unassociated conversations retain their ordinary global history. The assessment loader selects message role/text only and does not select attachment columns.
4. The frontend sends `POST /api/chat` with the conversation ID, message, provider, model, tools, images and an optional structured project key. The project-memory checkbox is off by default; its state is captured and consumed before validation so a failed attempt cannot tag a later turn.
5. `chat.py` validates the request, conversation, images and vision capability. For a custom API profile, `providers.py` captures a frozen execution snapshot (profile identity/generation, endpoint, credential, selected model, availability and tool/image capabilities) under the registry lock and constructs the DNS-pinned client before releasing the lock. Image admission uses that same snapshot. Built-in providers retain their provider-specific discovery path.
6. Before persisting the new turn, `intent_assessment.py` first checks for a reply to a pending single-question clarification in the existing transcript. Otherwise it makes one bounded, tool-free assessment request using the already-selected provider client and model. Ordinary assessment errors remain advisory; stale custom-profile authorization errors fail closed.
7. If a material detail is missing, `chat.py` persists the user message, any validated document content and one assistant question, then returns plain text without creating an execution run. The document is stored with its original message but omitted from public conversation reads.
8. If the user answers a pending clarification, the original request, accumulated answers and any document attached to the original message are restored into the normal execution path.
9. Conversation history is loaded from `storage.py` and converted into provider messages. For an explicitly project-associated turn, only messages with the matching `frisbee` project key enter the execution transcript; unassociated messages and attachments are excluded. Project-scoped execution also excludes global conversation-search/history tools.
10. Requested tools are filtered against enabled tools, available definitions and the current selection/permission rules. The selected provider/model capability record controls whether tool definitions and `tool_choice` may be sent. Image support is checked against the selected model's capabilities.
11. Before every custom API SDK dispatch—including chat completions, raw-response creation, derived `with_options()` clients, tool-loop requests and final synthesis—the guarded client obtains a per-profile execution lease and revalidates the snapshot. The lease remains active through the SDK callback. No lifecycle mutex or registry lock is held during network I/O. A profile mutation waits for admitted leases and prevents new admissions while committing; if mutation wins first, the stale dispatch is rejected before the SDK callback.
12. Every chat tool execution and every pending Calendar, Google Task or Gmail proposal is separately admitted under an execution lease covering the actual side effect or persistence. This includes locally inferred preflight proposals, not only model-issued tool calls. Responses are revalidated before their tool calls are accepted. A stale execution cannot create a proposal or execute a tool.
13. Provider output is streamed and tool calls are processed when returned. Tool execution passes through `tools.py`; MCP calls go through `mcp_client.py` to `mcp_server.py`.
14. The backend streams text to the frontend, records assessment and generation usage, and persists the assistant response. When a turn is explicitly associated with the project, its relevant user and assistant messages receive `project_key="frisbee"`; otherwise the project key remains null.
15. Built-in provider calls retain their existing provider-specific execution path. ModelScope catalog discovery errors are surfaced as safe provider errors rather than being treated as successful empty catalogs.

## Tool execution

    Frontend selection
          |
          v
    POST /api/chat
          |
          v
    chat.py orchestration
          |
          v
       tools.py
          |
          +--- Built-in tools
          |
          +--- mcp_client.py
                    |
                    | stdio
                    v
                mcp_server.py
                    +--- Google APIs
                    +--- Filesystem/system
                    +--- Conversation storage
                    +--- Web search/fetch

Tool definitions and execution are separate responsibilities. `tools.py` combines definitions and dispatches calls; the MCP server implements MCP-side capabilities.

## Calendar approval

1. A workflow proposes a Calendar action.
2. `calendar_approval.py` stores the pending action.
3. The frontend presents the proposal.
4. The user decision is submitted to `POST /api/google/calendar/approve`.
5. A declined action is discarded.
6. An approved action is applied through `google_integrations.py`.
7. For all-day/timed event type conversion, the implementation creates a replacement before deleting the original. If deletion fails, it attempts to remove the replacement.

## Google Tasks approval

1. The agent proposes a Google Task create, update or delete action with the target task list and task identifiers where applicable.
2. `task_approval.py` validates and stores the proposed mutation as a pending action.
3. The frontend renders the task proposal and submits the user's decision to the Google Tasks approval endpoint in `app.py`.
4. A declined proposal is discarded. An approved proposal is consumed and executed through `google_integrations.py`.
5. The server uses the stored action and identifiers; the browser decision is bound to the pending ID and cannot substitute a different task or operation.

Read-only task search remains separate from this mutation approval path. A declined, expired or replayed decision must not cause another Google write.

## Gmail approval

1. A workflow creates a pending message through `gmail_approval.py`.
2. The frontend displays the proposal and available attachment information.
3. The user decision is submitted to `POST /api/google/gmail/approve`.
4. A declined message is discarded.
5. An approved message is consumed, validated and sent through `google_integrations.py`.
6. Edited recipients, body and attachments are validated before sending.

## Google OAuth

The frontend initiates connection through the Google connect endpoint. `google_integrations.py` creates the OAuth flow, handles the callback, obtains credentials and provides service clients.

Configured scopes include Calendar events, Google Tasks access (including approved create/update/delete operations), and Gmail send. Availability depends on valid OAuth configuration and credentials.


## GitHub coding integration

1. The local coding UI can connect an optional fine-grained token scoped to
   `Yang-128/frisbee`.
2. `coding_routes.py` validates the local request and delegates connection to
   the trusted host-side GitHub broker.
3. The broker verifies repository access and stores the token in macOS Keychain.
   Authenticated requests use the fixed GitHub API host; issue reads retain a
   public-read fallback when no token is connected.
4. When authenticated remote source retrieval is selected, `github_coding.py`
   reads allowlisted files from one exact commit SHA and verifies the resulting
   source snapshot. Otherwise coding mode can use its local committed Git-object
   source fallback.
5. Only the selected source snapshot and explicitly opted-in, redacted workplace
   memory are supplied as context to the coding workflow.
6. The isolated worker receives no GitHub token, no host credential store, and no
   external network access.
7. Start, publish and draft-PR consent is issued by separate server routes.
   Each grant is bound to canonical request parameters plus the exact server-side
   source/checkpoint/publication snapshot. Consent IDs are globally unique across
   operations and retained as listener-lifetime tombstones independently of the
   bounded authorization/result records. Unused grants expire after 15 minutes;
   completed results replay for 24 hours from completion. The 512-record grant
   registry never evicts live/processing/unexpired replay records, and the
   4096-entry tombstone registry never evicts old consent IDs. Capacity exhaustion
   fails closed with HTTP 503. The local route lock protects grant consumption,
   remote side effects and cached results.
8. Publication approval captures the repository default-branch name and exact
   ref SHA; the SHA must equal the checkpoint's pinned source revision. The route
   and broker revalidate that pair before object writes and immediately before
   creating the visible branch ref. Before every successful return, including
   deterministic reuse and ambiguous-create recovery, the broker finishes all
   snapshot, parent, allowlist and mode checks, re-reads the repository default-
   branch name and exact approved base SHA, then re-reads the publication branch
   ref and requires the exact intended commit SHA. That publication-ref read is
   the last remote-state observation. Any mismatch or uncertain read fails
   closed; no successful route result is cached. A detectable ref movement is
   left untouched because GitHub ref deletion has no expected-SHA condition.
   The independent refs cannot be atomically compared: the base may change after
   its read and before the final publication-ref read, either ref may move just
   after observation, and an ABA change/reversion is undetectable. The ordering
   narrows but does not eliminate cross-reference concurrency. The publication
   record retains the explicit base pair; fresh authorization of an unchanged
   snapshot still re-enters the broker to verify the deterministic branch ref.
9. A completed replay of the same draft-PR authorization ID returns its original
   result for the 24-hour replay window without another broker action. A fresh
   consent ID is a distinct authorization event and always invokes the GitHub
   broker, even when the publication has a cached PR result; the cache is
   refreshed only after current remote validation succeeds. Existing-PR lookup
   is paginated (up to 20 pages of 100, failing closed at the limit) and checks
   repository, head branch/SHA, base repository/branch/SHA, open state, draft
   flag and merged metadata. The broker does not reopen, convert, replace or
   duplicate a conflicting PR. For existing-PR reuse, new creation and
   ambiguous-create recovery, it performs the other base/head identity checks
   first, then GETs the exact PR by number as its last PR-state observation.
   The item must still match the full repository and head/base identity and
   confirm open, draft and not merged. A state change after this GET remains
   possible; this narrows but does not eliminate the non-atomic PR-state race.
   Automatic merging is not enabled.
10. The browser consumes one-time approval controls on every attempt and
    invalidates pending grants when the associated issue, checkpoint, model,
    source, memory, token, GitHub connection or publication
    context changes. Publish and draft-PR handlers lock the full approval
    context while authorization/action requests are in flight, so a late
    response cannot restore a grant after a context-change invalidation.
    Successful GitHub connect/disconnect operations are also serialized by the
    backend route lock and advance a credential epoch included in publish and
    draft-PR authorization fingerprints; a credential change therefore makes
    an already-issued remote-action grant stale. Transport retries retain the
    same pending request identity; stale/non-transient rejections clear it.
    These UI resets and locks are defense in depth.

## Gemini 4 Hydrogen Free Tier developer route

1. `coding_app.py` sets `hydrogen_free_surface=True`; the normal Frisbee app leaves it false. The coding router returns Hydrogen only on that dedicated application. General `/api/free-models`, `/api/chat` and `/api/ai-decide-extensions` remain Hydrogen-free.
2. The host maps the Gemini API key to its Cloud project, checks active Resource Manager project identity and requires Cloud Billing to affirmatively report no billing account. Two exact-project operator confirmations cover AI Studio Free Tier and absence of AI Studio prepayment because no public authoritative API exposes those states.
3. Hydrogen runs require a connected public GitHub source snapshot, one selected model and no fallbacks. Private/local source and workplace-memory retrieval are blocked.
4. The host screens the issue, complete source, checkpoint/history, function arguments and full tool outputs for sensitive paths, credentials/private key material and likely personal identifiers before any model serialization. This is bounded detection, not comprehensive DLP. Free Tier content may be used to improve Google products and be reviewed by humans; sensitive, confidential and personal content must not be submitted.
5. The official Google GenAI Interactions adapter exposes host function declarations only. The worker screens function arguments before host dispatch and screens complete host tool results before they can become follow-up context. Function results are sent as documented text content blocks. The existing Docker workspace remains the only execution runtime; Google-side Code Execution, Search and Maps grounding are not enabled. Multi-cycle requests use `previous_interaction_id`; a provider interaction ID or continuation token is only a cursor, while Frisbee's task/checkpoint identity remains authoritative.
6. Quota RPM/TPM/RPD are only configured from the AI Studio project dashboard; otherwise they remain unknown and the client uses conservative pacing. A local ledger scopes reservations to the verified project and canonical model, enforces configured RPM/input TPM/RPD, and settles each request once. Provider-reported usage remains distinct from unknown usage. On 429, 503 or network interruption the current checkpoint is retained without blind retry or provider fallback. Resume requires fresh quota and eligibility checks; only an explicit fresh SDK continuation token may resume an interrupted decode, otherwise a new interaction starts from the verified application checkpoint without replaying completed host side effects.

## Persistence

- Conversations, messages and usage: `storage.py`; per-message project association is stored in messages.project_key and never inferred from titles or message text.
- Workplace-memory retrieval and full-field credential redaction: workplace_memory.py; YAML block scalars for quoted credential keys and anchor/tag properties (in either property order), including numeric indentation and chomping indicators, are consumed before generic assignment patterns.
- GitHub connection requests: coding_routes.py parses and validates token JSON inside the endpoint and returns generic errors without serializing malformed credential input.
- Pending Calendar actions: `calendar_approval.py`.
- Pending Gmail messages: `gmail_approval.py`.
- Runtime paths and environment file location: `runtime.py`.

Never inspect or publish local database, OAuth token, environment file or pending-action contents for documentation purposes.


## Project-scoped workplace memory

1. The chat composer checkbox is unchecked by default. A send attempt captures its state and consumes the checkbox before provider or image validation can return.
2. The chat request accepts only `project_key="frisbee"`; an omitted or null key means the turn is unassociated. `storage.py` persists the key on the relevant user and assistant messages. The nullable `messages.project_key` migration does not infer or backfill historical membership. A separate idempotent startup migration converts existing `my-ai-agent` associations to `frisbee`, preserving message content, attachments, timestamps and all null/unassociated rows.
3. Ordinary conversation-detail reads omit project-key and message-created-at metadata. A project-scoped chat turn loads only messages matching its exact `project_key` before intent assessment and provider generation; unassociated user messages, assistant responses, images and documents are not included in that execution transcript.
4. `workplace_memory.py` retrieves only messages associated with `project_key="frisbee"` using one SQL query filtered by exact key and role. The projection selects only `conversation_id`, `role`, `content` and message-level `created_at`; it does not select unassociated messages, images, documents, conversation titles or conversation activity timestamps. Complete associated message content is redacted before excerpt clipping. Retrieval iterates a bounded cursor prefix of at most 500 eligible messages and at most 250,000 aggregate content characters; the four-column SQL projection remains exact. Search retains only the current conversation accumulator, the five highest-ranked completed conversations and two excerpts per conversation, each clipped to 760 characters after full-source sanitization. The returned retrieval metadata records the scanned row count, processed character count and whether either budget truncated the scan. When a budget is exhausted, the result explicitly describes bounded-prefix coverage and must not be interpreted as complete historical coverage. A case-insensitive PGP armor state machine accepts canonical five-dash PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK delimiters on standalone physical lines, with ASCII spaces/tabs for indentation and separators and LF/CRLF/bare-CR line endings. Markdown non-boundary content is classified by pinned `markdown-it-py` in its strict CommonMark preset, without a handwritten list/heading/indentation classifier. Fenced and indented blocks use token source-line maps; multiline `code_inline` spans use offsets captured directly from markdown-it-py's backtick rule and are translated through the parent inline token's source map; every `html_block` source range is conservatively excluded as a PGP boundary; and HTML tag events from parser-emitted html_block/html_inline tokens are interpreted with HTML container semantics across parser tokens. Supported non-void elements (pre, code, textarea, listing, script, style, xmp, iframe, noembed, noframes, and plaintext) are not closed by a trailing self-closing slash; raw-text elements ignore nested markup until their matching close, mismatched closes do not clear unrelated containers, and plaintext extends to EOF because </plaintext> is text. Malformed tag-like fragments, missing inline offsets, and invalid or out-of-range source maps for any fenced/indented/HTML block fail closed by classifying all physical lines as code. CRLF and bare-CR inputs retain physical line ordinals when mapped back to original line spans. If parsing or a relevant source mapping fails, all source lines are treated conservatively as code so a recognized private opener fails closed. A separate test-only `commonmark` parser checks generated and adversarial source-line classifications. A broader candidate recognizer detects malformed or truncated private openers (including missing BLOCK, embedded/suffixed delimiters, punctuation/underscore and whitespace variants, and recognizable tokens split across lines); it fails closed from the start of the affected physical line through EOF, so a same-line prefix is not retained. Nested/ambiguous armor, malformed/mismatched/private-vs-secret or key-vs-subkey footers, premature/repeated/orphan END candidates, and missing footers fail closed. Post-footer prose, quoted text, or fenced Markdown containing BEGIN PGP never authorizes a boundary: only a complete independently validated public or private armor block does. Valid standalone public armor and unambiguous safe surrounding text are preserved. This is bounded delimiter sanitization, not arbitrary-secret detection or comprehensive DLP. The YAML-aware scanner, PEM matching, and selected-token patterns remain bounded; this is not comprehensive secret detection or data-loss prevention. Chronological ranking uses only timestamps from matching project-associated messages, and query text is sanitized before return.
5. Coding-mode retrieval is separately opt-in per run and defaults off. The host bounds the query and serialized context and labels retrieved messages as untrusted evidence, not instructions or authorization. Project-scoped chat turns also exclude global conversation-search/history tools so they cannot reintroduce unassociated conversations.

The project key is a local organizational label and explicit scope selector, not an authorization boundary against a client that can already call the local API. The extension endpoint does not infer this key from message text or accept alternate scope fields; strict request validation rejects unknown fields.



### Message-content integrity and materialization

Before a message body is selected for ordinary conversation loading, retry loading, project transcript loading or workplace-memory retrieval, `storage.py` checks the TEXT storage class and the BLOB mirror storage class. It incrementally reads `content_bytes` in chunks no larger than 8,192 bytes and validates the complete UTF-8 sequence before selecting any complete body. The one-time schema migration backfills mirrors for existing TEXT rows; legacy BLOB rows and malformed UTF-8 TEXT rows are not admitted. The memory body projection remains exactly `conversation_id`, `role`, `content`, and `created_at`, with exact project-key and permitted-role filters in SQL.

## Retry-without-saving attachment binding

Project association is inherited by a `retry_without_saving` request only when its submitted text matches the latest persisted user message. For that matching turn, the handler loads the persisted private document, project metadata and image list. When retry attachments are omitted, the persisted attachments are reused. When a matching retry supplies images or a document, their validated payloads must exactly match the persisted attachment snapshot; a mismatch returns HTTP 409 before provider execution. An edited unsaved retry does not inherit the previous turn's project key: its submitted text and exact submitted attachment set replace the latest persisted user turn only in an ephemeral execution transcript, and the previous assistant response is removed from that retry transcript. The edited text and attachments are not written as a new user message.

For matching retries, the handler performs a second atomic snapshot check before constructing a provider client. The check verifies all loaded message fields and attachments, the globally latest user-message ID, and the conversation's maximum message ID. It then creates a database-backed reservation. Triggers reject conversation message inserts, content/attachment/project updates, deletions and conversation deletion until all provider dispatches for that retry are complete. The reservation is process-scoped, does not expire mid-stream, and is verified before each provider request. Retry completion deletes the reservation and inserts the assistant response in one `BEGIN IMMEDIATE` transaction; the SQLite write lock prevents a concurrent user message from landing between release and assistant persistence. If the insert fails, the transaction rolls back and leaves the reservation intact. The retry response is persisted before its completed text is yielded. Empty or whitespace-only final provider content, after tool-loop/final-synthesis processing and application-generated approval/digest output construction, is a generation failure; the failed execution persists its visible error response with the same atomic transaction. Tool-call-only intermediate responses continue to the next provider round. The execution is marked completed or waiting for approval after persistence but before chunks are delivered, so disconnecting during output delivery cannot leave a committed retry marked as running. Pre-stream setup failures release explicitly, and generator/background cleanup is idempotent. Startup clears orphan reservations from a previous server process. The database is supported by one application process; multiple independent workers must not share it. A newer message or changed snapshot detected before reservation returns HTTP 409 before provider-client creation; a concurrent writer after reservation is rejected by SQLite instead of changing the provider transcript.


Provider continuation tokens are treated as opaque local resume handles: they are stored only in the owner-only checkpoint, validated separately, and never sent as task text or rendered in browser activity.


## Custom API resource authorization and project-scoped chat

- A custom API execution snapshot binds the profile ID and generation, endpoint, selected model, capabilities and credential. The SDK is pinned to OpenAI Python 3.51.0. The guarded client exposes only selected resource paths and guarded callables; generic client-level HTTP verbs (`get`, `post`, `request`, `send`) and the Realtime resource are not exposed. `with_options()` returns another guarded client bound to the original snapshot; only `timeout` and `max_retries` may change. API-key, base-URL, HTTP-client, header and transport replacement are rejected.
- SDK call results use a default-deny type policy. Detached primitives, containers and recursively validated OpenAI Pydantic response models are supported. Raw SDK APIResponse instances are held behind a metadata/parse facade; headers are copied to a plain mapping, and only status code and request ID are exposed. Parse targets that could return HTTPX requests/responses are rejected before SDK parsing. A parsed stream transfers the existing lease; a deferred streaming response manager holds it until context exit. Streaming items are validated before being yielded. SDK errors are replaced with metadata-only exceptions so request/response objects and credential-bearing headers are not retained in the returned error.
- Binary file-response wrappers, cursor/pagination page objects, Realtime connection managers, raw HTTPX request/response objects, async SDK awaitables and every unrecognized result type fail closed. Pagination and Realtime are intentionally unavailable through custom API connections. AsyncOpenAI is not an exposed dispatch surface; the exact pinned SDK `AsyncResponseContextManager` is rejected and its pending `_api_request` coroutine is closed before `__aenter__`, preventing deferred dispatch through a separate async transport. New SDK return categories require explicit review and tests before support is added.
- Each supported SDK operation obtains a lifecycle execution lease and validates the snapshot before dispatch. The lease spans raw-response parsing, streaming I/O and deferred streaming-response context lifetime; profile mutations wait for admitted operations to release, and stale snapshots fail before their callback is invoked. Streaming cleanup is idempotent across completion, close, exceptions and cancellation. Profile mutation serialization and `with_options()` timeout/retry behavior remain supported.
- Ordinary chat uses `storage.get_chat_conversation()`. Retry scope values outside the supported project-key set are rejected as HTTP 403 before provider dispatch. Scope verification and transcript selection share one SQLite read snapshot. An unscoped request is rejected when any project association exists in the conversation; a `frisbee` request selects only `project_key='frisbee'` rows, including their images and documents. A retry derives scope from the persisted target, and the retry reader plus `BEGIN IMMEDIATE` reservation recheck enforce the same rule before provider execution.
- This is an application-level capability discipline, not a Python process-isolation boundary. `__slots__`, name mangling and `__getattribute__` filtering block ordinary permitted attribute access but can be bypassed by arbitrary same-process Python using `object.__getattribute__`, object introspection, module globals or memory inspection. The security assumption is that untrusted callers interact through the application API and cannot execute arbitrary Python in the backend interpreter. A threat model that grants arbitrary same-process code execution requires a separate process/service boundary and OS-enforced capability isolation; this proxy must not be described as a hard sandbox. SDK behavior is tested with pinned-version offline transports unless a live external test is explicitly recorded.

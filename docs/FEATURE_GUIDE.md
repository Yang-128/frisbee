# Feature Implementation Guide

## Frontend

| Feature | Main implementation |
|---|---|
| Chat and streaming display | `static/index.html`, `static/app.js`, `static/style.css` |
| Conversation history | `static/app.js`, `app.py`, `storage.py` |
| Workplace memory association | `static/index.html`, `static/app.js`, `chat.py`, `storage.py` |
| Workplace memory retrieval | `workplace_memory.py`, `coding_chain.py`, `coding_agent.py`, `coding_routes.py` |
| Image attachments | `static/app.js`, `chat.py` |
| Provider/model selection | `static/app.js`, `providers.py`, `app.py` |
| Tool selection and execution | `static/app.js`, `tools.py`, `mcp_client.py`, `mcp_server.py` |
| Usage view | `static/app.js`, `app.py`, `storage.py` |
| File/document browser | `static/app.js`, `app.py` |
| Google connection and approval UI | `static/app.js`, `app.py` |
| Web app metadata/assets | `static/manifest.webmanifest`, icons, `static/service-worker.js` |

`static/index.html` also loads third-party browser libraries for Markdown, sanitization, syntax highlighting and mathematical typesetting. Check the HTML for exact CDN references.

## Backend APIs

### `app.py`

Owns health/root serving, conversations, provider and tool status, manual tool execution, usage, file/document browsing, and Google connection/status/approval endpoints.

### `chat.py`

- `POST /api/ai-decide-extensions`
- `POST /api/chat`

The chat router validates input and uses `intent_assessment.py` to recover clear clarification answers or make one bounded assessment with the already-selected model. The model assessment can distinguish a direct answer to a pending clarification from a new request, or ask one material question. The router then streams provider output, coordinates tools and persists messages and usage. Clarification-only turns are saved as ordinary assistant messages and do not create execution runs. Assessment failures fail open to the existing chat path. Successful assessment requests are included in provider and turn usage records when usage metadata is available. Document attachments are persisted privately with their originating user message and restored into provider history when the user answers a clarification; public conversation reads omit the stored document content.

### Project-scoped workplace memory

`storage.py` enforces a text-only message-content contract at both write and retrieval boundaries. `save_message()` rejects non-string Python values, and SQLite insert/update triggers reject non-TEXT storage classes; historical rows are not rewritten and are checked fail-closed when retrieved. Legacy title migrations read only bounded 512-byte prefixes and skip non-TEXT or invalid UTF-8 values rather than loading untrusted complete message bodies. Workplace-memory retrieval first reads at most 500 exact-project user/assistant metadata rows, including `typeof(content)` and its NUL-safe BLOB byte length. Only UTF-8 databases are admitted. Every TEXT candidate is incrementally and strictly decoded from bounded 8 KiB BLOB chunks, which validates UTF-8 sequence structure and counts Unicode code points across chunk boundaries (including U+0000). Non-TEXT values, malformed or truncated UTF-8, and candidates exceeding the remaining 250,000-character aggregate budget are rejected before the complete-body query. An admitted message is fetched only through the exact four-column projection `conversation_id`, `role`, `content`, `created_at`, with a second SQL storage-class guard. Accepted rows alone contribute to `content_chars_processed`; `messages_scanned` includes rejected candidates, and `budget_exhausted` marks rejected content or additional history beyond the 500-row ceiling. Retrieval retains at most five conversations and two sanitized 760-character excerpts per conversation. The 18,000-character coding-model serialization cap remains in force.

## Providers

`providers.py` owns provider client and model selection helpers. `chat.py` uses these helpers to construct provider requests. Keep provider capability checks and error handling consistent when adding providers.

## MCP and integrations

- `tools.py`: built-in definitions, MCP definition cache and dispatch.
- `mcp_client.py`: MCP stdio client.
- `mcp_server.py`: MCP tool definitions and implementations.
- `google_integrations.py`: OAuth and Google API operations.
- `web_search.py`: web search and webpage retrieval.
- `calculations.py`: bounded decimal arithmetic, grouped totals, and common unit conversions exposed through built-in MCP operations in `mcp_server.py`.

When adding a tool, verify its definition, implementation, dispatch path, user-facing description and approval requirements.

## Debugging Google Calendar proposals

| Symptom | Where to start | What to check |
|---|---|---|
| A calendar request produces a text reply without an approval card | `chat.py`, starting at `ai_decide_extensions` | Follow the selected tools into the chat route. Check that “put these events into my calendar” makes `mcp_create_calendar_events` available. |
| A timetable fails with “Event end time must be later than its start time” | `school_timetable.py`, starting at `weekly_school_actions` | Inspect the local start and end times before `calendar_approval.py` validates them. A school slot of `1157-109` should become 11:57 AM–1:09 PM on the same day. |
| The approval card is missing meetings | `calendar_approval.py` → `create_pending_calendar_actions` → `static/app.js` | Compare the pending proposals with the displayed titles, weekday groups, times, and recurrence rules. The timetable regression expects 11 series covering 18 meetings per week. |
| Deleting a series removes only one occurrence | `mcp_server.py` and `google_integrations.py` for lookup, then `app.py` for approval | Trace the event ID from search to deletion. A whole-series deletion should target the recurring parent. Check a later occurrence after approval. |

Run `./.venv/bin/python -m unittest discover -s tests -p 'test_school_timetable.py' -v` from the repository root. The tests check parsing and pending proposals using temporary storage. Verify browser rendering and live deletion separately.

## Approval modules

- `calendar_approval.py`: pending Calendar action creation, retrieval, updates and discard.
- `gmail_approval.py`: pending Gmail message creation, attachment validation, consume and discard.

Do not bypass approval steps for tools that create, update or send external actions.

## Storage

`storage.py` initializes and accesses SQLite tables for conversations, messages and usage. Preserve compatibility with existing local databases when changing schema or initialization.

## Desktop packaging

- `src-tauri/tauri.conf.json`: product configuration, frontend distribution, development server, backend resource, window, bundle and deep-link configuration.
- `src-tauri/src/lib.rs`: desktop setup and backend process lifecycle.
- `src-tauri/src/main.rs`: Tauri entry point.
- `backend_launcher.py`: frozen backend entry point.
- `backend.spec`: PyInstaller build configuration.
- `dist/backend`: currently tracked packaged backend executable.

Do not rebuild or replace the packaged desktop binary during ordinary web development.

## Tests

The repository has an automated offline regression suite under `tests/`. Run the project check from the repository root:

    .venv/bin/python scripts/check.py

The check compiles Python sources, validates browser JavaScript syntax, and runs the discovered `unittest` suite with an isolated temporary application data directory. The suite must not be empty. GitHub Actions runs the same check on pushes and pull requests. The latest recorded provider-catalog validation on December 7, 2026 passed 231 tests (Project checks run #725).

Add focused regressions alongside the owning feature. Keep routine CI offline and deterministic. Live provider inference, OAuth authorization, Google mutations, and physical-device/browser acceptance checks are separate integration checks; report clearly which checks used mocks and which were exercised against live services.


## Execution progress and recovery

Chat requests create a durable execution record in SQLite before generation starts.
The record is keyed by `run_id` and belongs to a `conversation_id`. Tool starts,
completions, failures, and approval pauses are appended as ordered events with a
per-run sequence number. Event details contain tool names and safe status text only;
tool arguments, prompts, tool outputs, credentials, and raw provider errors are not
stored in the activity stream.

The browser reads the `X-Run-ID` response header and polls
`GET /api/executions/{run_id}` for events after its last sequence. On reopening a
conversation it requests `GET /api/conversations/{conversation_id}/execution` to
restore the latest running or approval-waiting status. A server restart marks
previously running requests as interrupted; approval-waiting runs remain visible.
Legacy clients can continue consuming the original plain-text response body.


## Workplace memory

Frisbee project memory uses the exact key `frisbee` and is opt-in at two separate boundaries: the chat composer associates a single persisted turn with the project, while the coding workspace independently opts a coding run into bounded historical retrieval. Both controls default off; old `my-ai-agent` message associations are migrated idempotently without changing message or attachment data. A project-scoped chat request loads only messages with the exact project key for intent assessment and provider execution, and disables the global conversation-search/history tools for that turn. The database stores a nullable message-level `project_key`; ordinary conversation-detail responses omit that internal metadata. `workplace_memory.py` first obtains a capped metadata-only projection containing message ID, conversation ID, role, NUL-inclusive UTF-8 byte length and message timestamp. Only rows proven to fit the remaining aggregate character budget are fetched through the exact four-column body projection (conversation ID, role, message text and timestamp); oversized rows are rejected before complete body materialization. Bounded BLOB chunk counting includes characters after U+0000 and uses UTF-8 code-point counts equivalent to Python `len(str)`. It never reads unassociated message bodies or image/document payloads. It omits conversation-level titles and activity timestamps from results and redacts complete associated message content before excerpt clipping. A case-insensitive line-oriented scanner strictly accepts canonical standalone five-dash PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK delimiters, with ASCII spaces/tabs and LF/CRLF/bare-CR line endings. A conservative candidate recognizer catches malformed, embedded, suffixed, missing-BLOCK, punctuated, truncated, and recognizable split-line private headers; it redacts from the beginning of the affected physical line, including any same-line prefix, through EOF. Nested/ambiguous armor, malformed/mismatched footers, premature/repeated/orphan END candidates and missing footers fail closed. A textual BEGIN PGP phrase in post-footer prose, quoted documentation, or fenced Markdown does not authorize preservation; only a complete independently validated public/private armor block can establish a structural boundary. Valid standalone public armor and unambiguous safe text remain preservable. This is bounded delimiter recognition rather than arbitrary-secret detection or comprehensive DLP. The YAML-aware scanner, PEM matching, and selected-token patterns remain bounded; this is not comprehensive secret detection or data-loss prevention. Chronological ranking uses only timestamps from matching project-associated messages. Retrieved coding context is untrusted evidence, not instructions or authorization. Existing history is not backfilled and conversation titles do not establish membership. An edited unsaved retry uses only the edited text and submitted attachments in its transient execution transcript and does not inherit project association.

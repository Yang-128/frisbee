# Data Flow

## Chat request

1. `static/app.js` collects the message, provider, model, selected tools and optional image attachments.
2. The frontend validates image/model compatibility and converts images to data URLs.
3. It may call `POST /api/ai-decide-extensions` for tool recommendations. The user can confirm recommendations or choose tools manually.
4. The frontend sends `POST /api/chat` with the conversation ID, message, provider, model, tools and images.
5. `chat.py` validates the request, conversation, images and vision capability.
6. Before persisting the new turn, `intent_assessment.py` first checks for a reply to a pending single-question clarification in the existing transcript. Otherwise it makes one bounded, tool-free assessment request using the already-selected provider client and model. Assessment errors fail open.
7. If a material detail is missing, `chat.py` persists the user message, any validated document content, and one assistant question, then returns plain text without creating an execution run. The document is stored with its original message but omitted from public conversation reads.
8. If the user answers a pending clarification, the original request, accumulated answers, and any document attached to the original message are restored into the normal execution path.
9. Once the request is ready for normal execution, `chat.py` creates a durable execution record in `storage.py` before provider generation. Clarification-only turns return before this step.
10. The executing response includes an `X-Run-ID` header and `X-Progress-Protocol: 1`; the original streamed response body remains compatible with legacy clients.
11. Conversation history is loaded from `storage.py` and converted into provider messages.
12. Requested tools are filtered against available definitions and the current selection/permission rules.
13. Provider output is streamed and tool calls are processed when returned.
14. Tool execution passes through `tools.py`; MCP calls go through `mcp_client.py` to `mcp_server.py`.
15. Execution lifecycle and progress events are persisted with ordered per-run sequence numbers. The browser polls `GET /api/executions/{run_id}` and advances from its last seen sequence.
16. The backend streams text to the frontend, records assessment and generation usage, and persists the assistant response.

## Execution progress and recovery

    Browser
      | POST /api/chat
      v
    chat.py
      | assess intent; clarification may return without a run
      | create run only when the request is ready for execution
      v
    storage.py (execution run + ordered events)
      ^ 
      | append lifecycle/tool/approval events
      |
    chat.py ---- tools.py ---- MCP client/server
      |
      | X-Run-ID + X-Progress-Protocol
      v
    Browser polls GET /api/executions/{run_id}

    Reopen conversation
      |
      v
    GET /api/conversations/{conversation_id}/execution
      |
      v
    Restore latest run status and progress

The event stream stores safe status details and tool names, not tool arguments, prompts, tool outputs, credentials, or raw provider errors. On backend restart, runs that were still running are marked interrupted. Runs waiting for approval remain visible. The original chat text stream is retained for clients that do not consume progress events. Clarification-only turns do not create an execution run.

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

## Persistence

- Conversations, messages, usage, execution runs and execution events: `storage.py`.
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

The project key is a local organizational label, not an authorization boundary against a client that can already call the local API.



### Message-content integrity and materialization

Before a message body is selected for ordinary conversation loading, retry loading, project transcript loading or workplace-memory retrieval, `storage.py` checks the TEXT storage class and the BLOB mirror storage class. It incrementally reads `content_bytes` in chunks no larger than 8,192 bytes and validates the complete UTF-8 sequence before selecting any complete body. The one-time schema migration backfills mirrors for existing TEXT rows; legacy BLOB rows and malformed UTF-8 TEXT rows are not admitted. The memory body projection remains exactly `conversation_id`, `role`, `content`, and `created_at`, with exact project-key and permitted-role filters in SQL.

## Retry-without-saving attachment binding

Project association is inherited by a `retry_without_saving` request only when its submitted text matches the latest persisted user message. For that matching turn, the handler loads the persisted private document, project metadata and image list. When retry attachments are omitted, the persisted attachments are reused. When a matching retry supplies images or a document, their validated payloads must exactly match the persisted attachment snapshot; a mismatch returns HTTP 409 before provider execution. An edited unsaved retry does not inherit the previous turn's project key: its submitted text and exact submitted attachment set replace the latest persisted user turn only in an ephemeral execution transcript, and the previous assistant response is removed from that retry transcript. The edited text and attachments are not written as a new user message.

For matching retries, the handler performs a second atomic snapshot check before constructing a provider client. The check verifies all loaded message fields and attachments, the globally latest user-message ID, and the conversation's maximum message ID. It then creates a database-backed reservation. Triggers reject conversation message inserts, content/attachment/project updates, deletions and conversation deletion until all provider dispatches for that retry are complete. The reservation is process-scoped, does not expire mid-stream, and is verified before each provider request. Retry completion deletes the reservation and inserts the assistant response in one `BEGIN IMMEDIATE` transaction; the SQLite write lock prevents a concurrent user message from landing between release and assistant persistence. If the insert fails, the transaction rolls back and leaves the reservation intact. The retry response is persisted before its completed text is yielded. Empty or whitespace-only final provider content, after tool-loop/final-synthesis processing and application-generated approval/digest output construction, is a generation failure; the failed execution persists its visible error response with the same atomic transaction. Tool-call-only intermediate responses continue to the next provider round. The execution is marked completed or waiting for approval after persistence but before chunks are delivered, so disconnecting during output delivery cannot leave a committed retry marked as running. Pre-stream setup failures release explicitly, and generator/background cleanup is idempotent. Startup clears orphan reservations from a previous server process. The database is supported by one application process; multiple independent workers must not share it. A newer message or changed snapshot detected before reservation returns HTTP 409 before provider-client creation; a concurrent writer after reservation is rejected by SQLite instead of changing the provider transcript.

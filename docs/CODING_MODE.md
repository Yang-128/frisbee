# Experimental local coding mode (#135)

## Goal

An issue-to-patch workflow defaulting to `gemini-3.5-flash-lite`, using existing provider credentials and accounting, with explicitly approved free-model handoffs. It is a narrow first implementation of #135, not a finished autonomous development system.

The workflow supports open issues in `Yang-128/my-ai-agent`, selected source files, model-driven inspection and edits, isolated terminal commands, bounded retries, independently computed diffs, and a final standard check. It does not grant terminal access to normal chat, modify the live checkout, or install project dependencies during a run. An optional fine-grained GitHub token enables authenticated issue and pull-request context and retrieval of a commit-pinned remote source snapshot; without that connection, issue reads retain their public-read fallback and source retrieval can use local committed Git objects. The token is stored in macOS Keychain through the trusted host-side broker and is never passed to the isolated worker. Publishing a reviewed snapshot to a new issue branch and opening a draft pull request require separate explicit approvals. The workflow does not merge pull requests automatically or modify the live checkout.

## Local setup (macOS source checkout)

1. Review this branch and the committed source that may be sent to Gemini. Keep API keys, personal data and local database contents out of Git. Only use accounts whose free-tier/billing settings you have verified. Provider eligibility and rate limits are account-specific; this version does not guarantee free billing.
2. Install and start a trusted local Docker-compatible Linux engine (e.g. Docker Desktop if eligible). This is a new prerequisite; a Git worktree alone does not isolate executable code. The Docker socket must not be exposed remotely. Only a local Unix-socket Docker context is accepted.
3. From the source checkout with its Python environment set up, explicitly build the worker image. The build uses network access to fetch base images and install the reviewed project's requirements; its build context contains only the worker files and requirements, not the checkout.

       .venv/bin/python scripts/build_coding_image.py

4. Start the separate loopback-only coding listener. It generates a random session token in the terminal. Do not publish or forward this listener, store the token in Git, or paste it into a model.

       bash scripts/start-coding.sh

5. Open http://127.0.0.1:8001/coding, paste the local token in the password field, choose a small **open** issue, confirm source-sharing and account billing, then click **Fix issue**. Start with a bounded bug or test issue, not a large multi-feature roadmap item. Watch the tool calls and test results. Press Stop to request cancellation; an in-flight provider call can take up to its configured timeout.
6. Download the proposed patch, inspect it, and check the source commit. A passing check is not proof that all issue requirements are satisfied. Review new/changed tests and security-sensitive code. After separate approval, apply it only to a clean compatible branch/worktree, run the standard checks again and review the final diff.

       git rev-parse HEAD
       git status --short
       git apply --check /path/to/downloaded.patch
       # After reviewing and separately authorizing:
       git apply /path/to/downloaded.patch
       .venv/bin/python scripts/check.py
       git diff --check

The normal server is not restarted by this workflow. The coding listener uses the existing application provider settings; in a separate checkout, configure its data directory and credentials intentionally. Stop the listener with Ctrl-C when finished.

## Data flow

`coding_routes.py` (local token, explicit scope, single active run) → `coding_agent.py` (authenticated GitHub issue API with public-read fallback, selected model, tools, usage) → `coding_chain.py` (commit-pinned authenticated remote source snapshot or local committed-source fallback) → `terminal_runner.py` (Git object snapshot and isolated Docker controller) → trusted read-only `coding_sandbox/worker.py` (source inspection/edit) or bounded commands → model iteration → host-side diff and final checks → user review.

The GitHub issue body, source and tool output are data, not authorization. Model tools never execute host commands. The trusted host starts the worker with no host mounts, no external network, non-root user, dropped capabilities, no-new-privileges, read-only root, temporary workspace and bounded CPU/memory/processes. The local Docker image must be built explicitly; the runner will not pull it automatically. Credentials are used by the selected host-side provider client, not passed to the worker. Do not configure a remote or untrusted Docker engine. Host subprocess cancellation and timeout terminate the complete process group so child processes cannot outlive the supervised command or keep its output pipes open. A cancelled/failed run returns the latest checkpoint identifier when a saved checkpoint exists, so the UI can reload the work.


## Optional authenticated GitHub integration

Coding mode can use an optional fine-grained token scoped to `Yang-128/my-ai-agent`.
The trusted host-side GitHub broker verifies repository access and stores the token
in macOS Keychain. Authenticated requests are sent only to the fixed GitHub API
host. Source retrieval selects allowlisted files from one exact remote commit
snapshot; when authenticated remote retrieval is not selected or available, the
workflow can use the local committed Git-object snapshot.

The token is never included in the coding worker environment, source snapshot,
additional model context, or worker mounts. The isolated worker has no external
network access. Publishing a reviewed checkpoint to a new issue-specific branch
requires explicit approval. Opening a draft pull request from that published
branch requires a separate explicit approval. Neither action merges a pull
request, and no automatic merge is enabled.

Publication verification is derived only from the latest checkpoint history
entry, so a test result from an older source snapshot is never reused. An exact
integer `exit_code` of `0` is reported as passed; any nonzero integer (including
a negative subprocess signal return code) is reported as failed; missing or
malformed metadata is unavailable.
Failed or unavailable checks do not by themselves block the explicitly approved
branch publication. The server binds the derived result to the checkpoint ID,
issue, source revision, snapshot version, branch and commit. The draft PR body
reports that recorded state rather than asserting success, and always requires
CI to be rerun and the PR reviewed before merging. Verification status supplied
by the browser is ignored.


## Gemini 4 Hydrogen Free Tier in Coding Mode

Google's Gemini API Standard Free Tier pricing table lists both input and output
tokens for `gemini-4-hydrogen` as **Free of charge**. The separate Standard Paid
Tier lists $1.50 input and $7.50 output per million tokens. Coding Mode treats
Hydrogen as a free-listed Gemini model only when all of the following hold:

- Google's current Gemini pricing page lists both Standard Free Tier input and
  output prices as free.
- The configured Gemini API project exposes Hydrogen through both the native
  model list and the OpenAI-compatible Chat Completions model list.
- The model passes the existing function-calling and minimum-context checks.

The ordinary chat model catalog still hides Hydrogen, and
`is_paid_coding_only_model()` remains in place so Hydrogen cannot be selected in
normal consumer chat. The local Coding Mode catalog does not return the legacy
paid-model list. If Google's Free Tier listing or the project's model access
disappears, Hydrogen is omitted or rejected; Coding Mode does not silently fall
back to paid inference.

**Free Tier is not a per-account quota guarantee.** Gemini API limits are
project-specific, change over time, and must be inspected in the Google AI
Studio dashboard. A model appearing in the public Free Tier pricing table and
the project's model listing does not guarantee available requests or tokens.
A project with an associated active Cloud Billing account is treated as a Paid
Service under Google's terms; do not select Hydrogen through this free path
unless AI Studio confirms that this exact project is eligible for Free Tier and
has no active Cloud Billing account linked. The page requires that explicit
per-run confirmation. Quota or policy rejection is surfaced as a failed stage,
with no automatic paid fallback.

Google's Unpaid Services terms allow submitted prompts and generated responses
to be used to improve Google products, including possible human review. Do not
send personal, sensitive, or confidential information. The Coding Mode UI
requires a per-run acknowledgement before Hydrogen can start, blocks
workplace-memory retrieval for that run, and explains that the selected source
must be inspected and sanitized. The Gemini API terms also require use by an
adult developer for professional or business purposes, not consumer use, and
prohibit API clients directed to or likely accessed by under-18s. This path
therefore remains confined to the loopback-only developer workspace; it must
not be exposed through ordinary chat or an under-18-accessible consumer service.

The existing `paid_candidates()`, `gemini_hydrogen.py`, CountTokens preflight,
reservation/settlement logic, and explicit paid budget checks are retained as
legacy reference code for possible future use. They are not returned by the
current Coding Mode catalog and are not available as a dropdown choice.


## Free-model continuation and saved sessions

After entering the local session token, click **Load free models and saved sessions**. Choose a first model and up to two distinct fallback models in the order you authorize. The catalog uses enabled, credentialed Gemini, Groq and OpenRouter providers, published free listings, tool support and an advertised context of at least 65,536 tokens. OpenRouter entries must also have an explicit `:free` model ID. Discovery and model metadata may be incomplete; unavailable or unverified choices are excluded. Free listings cannot certify an individual account's billing tier. Confirm all selected accounts' billing settings and source-sharing authorization.

Each stage has its own time/request/token budget and records the actual provider/model. Before dispatch, eligibility and locally known quota information are checked again. An incomplete stage hands off to the next authorized eligible model; the new model receives a fresh context with the original issue, recent checkpoint metadata, changed paths and the restored source snapshot. It does not replay previous tool calls. A completed candidate stops the chain for human review. No unselected provider or paid fallback is authorized.

Source snapshots and bounded handoff history are saved atomically under `~/.my-ai-agent/coding-checkpoints`, outside the Git checkout (directory mode 0700, files mode 0600). They are ordinary local files, not encrypted. There are at most twelve saved checkpoints. The screen can reload, resume, or delete saved sessions. Resume requires the same issue and exact original base commit; no automatic rebasing. Checkpoints created with this version survive listener restarts, but older patch-only runs are not retroactively imported. Download important patches before restarting an older listener. Final diffs always compare against the original committed source, including changes across models.

## Issue-directed execution

The runner extracts ordered directions from the issue's latest "Next change" section, or its implementation directions, plus outstanding acceptance criteria. The original issue, current committed source and roadmap context remain available. Workers report each item with concrete evidence using a dedicated progress tool; these reports are model assertions, not independent verification. A passing standard check with unresolved plan items produces a partial-review patch and continues to the next authorized model. Plan reports are checkpointed with each successful source edit and stage boundary. Prior reports are restored only for matching issue text and the current evidence format with passing standard checks. Any later source change or failed check invalidates those reports. Changed issue text requires reassessing coverage against the new directions. Issues without structured directions use the original loop.

## Coding efficiency and evidence

The worker exposes separate schemas for listing, scoped literal search, numbered source reads, exact edits, creation, commands and focused unittest discovery. It accepts only bounded workspace-relative source paths and sandbox commands. A common host interpreter path is normalized to the sandbox Python; no host shell is exposed.

The runner sends small navigation context and retains only the last three complete assistant/tool turns plus current host state as the history grows. Earlier tool results can be reread when necessary. It records actual source changes and rejects a completion report without a cited changed path; acceptance reports additionally require an observed passing test command for the current snapshot. Any subsequent edit or failed check invalidates those claims. These checks constrain model assertions; they do not prove semantic acceptance or replace human review.

On resume, the runner executes up to three changed test files first, carries forward bounded check diagnostics, and avoids repeating a failed full suite on an unchanged checkpoint of the current evidence format. Command output retains the tail, including normal unittest failure tracebacks, rather than only the beginning. A successful edit is saved before the next inference, though interruption during an edit/snapshot itself can still lose that edit. Groq uses max_completion_tokens and provider errors include only allowlisted diagnostic categories, not raw request/response data. Live Groq compatibility still needs verification.

## Limits and known gaps

- 32 inference attempts per stage (including retries), up to three stages, bounded output and context, a 400,000 reported-token threshold and approximately ten-minute iteration budget (final checks and cleanup can take additional time). Requests are paced at least 5.5 seconds apart. A temporary HTTP 429 triggers a cancellable cooldown of at least 65 seconds and at most two retries in the same workspace; a reported daily quota or delay above 90 seconds ends the loop. Dedicated source edit tools, an inspection checkpoint and at most two no-edit completion reminders encourage actual implementation without requiring unsafe or unrelated changes. Existing changes are tested and exported as an incomplete patch if rate or iteration budgets are exhausted. These safeguards cannot guarantee free-tier availability and do not account for activity from other clients.
- The sandbox is restricted to a committed allowlist of UTF-8 text files, no uncommitted changes or Git metadata. Binary assets, hidden files, packaged artifacts and native desktop source are not included; some tasks/tests will therefore be unsupported. Do not attempt to bypass the allowlist. The patch represents supported text changes only.
- Standard checks run inside the isolated worker, whose source/tests are mutable. The host protects the original check script and verifies the source snapshot did not change during final checks. A hostile project/test can still falsify its own assertions; independent human review and fresh checks are required. No guarantee of full security against a compromised Docker engine or kernel.
- Live activity is held in memory; successful edit and stage checkpoints persist locally. No remote/phone access, multi-project selector, or automatic commit/apply. A process crash during an edit or checkpoint can lose work since the preceding saved edit. If the server is forcibly terminated, check `docker ps -a --filter name=my-ai-agent-coding-` and remove only the named abandoned coding worker after confirming no run is active.
- Provider calls use existing quota/accounting integration; failed requests and unreported token usage may not be fully represented. The local token and same-origin checks are not a replacement for remote authentication.
- #99's portable context is consumed when merged; before then the current README and architecture/feature guide are used. #133 adds broader task-aware recommendations and automatic evidence-based ranking later; this MVP uses the user's chosen free-model order.

## Validation

Run `.venv/bin/python -m unittest discover -s tests -p 'test_coding_agent.py' -v`, `.venv/bin/python -m unittest discover -s tests -p 'test_terminal_runner.py' -v`, `.venv/bin/python -m unittest discover -s tests -p 'test_coding_routes.py' -v`, and `.venv/bin/python scripts/check.py`. The offline tests mock providers and the workspace; they verify issue-to-patch orchestration, source policy, protected actions, host diffs, process-group cancellation and checkpoint references after cancellation. They do not prove real model behavior or Docker isolation.

Also run `.venv/bin/python -m unittest discover -s tests -p 'test_coding_chain.py' -v` to verify cross-provider handoffs and checkpoint restoration. A real cross-provider run still requires testing.

Before closing #135, build the image and run `.venv/bin/python scripts/smoke_coding_sandbox.py`. This opt-in test checks non-root execution, absence of host credentials/mounts, network isolation, symlink rejection, nonzero command exits, cancellation and container cleanup. Then test the actual local worker with a small open issue, record actual Gemini request/token counts, targeted/full test results and the reviewed patch. Independently verify filesystem/network isolation, cancellation and cleanup on macOS. Check remaining issue #135 acceptance criteria before marking complete.


## Manual external web development

The coding page also supports a manual workflow with any web conversation model. Enter the local coding token and an open issue number. Use **Load saved sessions only** to resume an existing checkpoint, without contacting API providers. Select the same session when switching web providers; select New coding session only to start independent work.

1. Leave automatic source selection enabled. Optionally enter the next milestone in plain language. The coordinator combines issue references, the latest checkpoint's changed files and handoff summary, the feature/data-flow guides, and one-hop local Python imports. Manual selection is an exact override. Approve prompt preparation, generate the latest prompt, and inspect the exported committed/project-workspace source for sensitive material.
2. Copy the prompt into a web model of your choice, following its terms and free-tier limits. No browser automation, provider API key, or desktop installation is required.
3. Paste the complete JSON object returned by the model, label the developer, and explicitly approve import and isolated testing.
4. The host rejects responses for an older base commit, workspace hash, session ID, or prompt ID. An export invalidates older responses for the same session even if its files did not change. Edits must match existing exported text exactly or create an approved new source file. The protected check runner cannot be changed. Invalid edits are rejected atomically.
5. The candidate is saved locally before offline Docker tests run; failed tests and blocked responses are retained for the next prompt. The next prompt uses the latest saved files and diagnostics, regardless of provider. If a web model is exhausted, simply generate another prompt for the same session and paste it into a different provider.
6. Review the accumulated patch against the recorded base commit. Passing standard tests do not prove that all issue requirements are complete. Nothing is applied, committed, or pushed automatically.

The snapshot is the latest saved version within the chosen session, not an automatic fetch/rebase of GitHub main. A new external session starts at HEAD. When resuming an external session, the coordinator reads the exact recorded base commit from local Git objects, even after the coordinator itself has been updated. If the original commit is unavailable locally, export fails rather than rebasing. API-driven coding still requires its matching checkout. Source selection is capped at 30 files and 320 KB per prompt. Automatic selection ranks task and handoff references, current source and dependencies, includes whole files that fit, and displays omitted related paths. A narrower milestone or exact manual selection may be needed; discovery is heuristic, not a complete runtime dependency graph. Narrow it if a provider has a smaller context limit. Only manually selected, reviewed code should be shared. Session locking is within the local coding server; run one coding server against the checkpoint directory at a time.

## Compact external development packages

The web developer screen defaults to the automatic 64 KB compact profile. Select DeepSeek (64 KB), Extra compact (32 KB), or another provider profile; these are conservative local UTF-8 byte targets rather than verified provider context or paste limits. The 320 KB large profile retains the whole-file packaging behavior. Compact profiles use exact whole source files or line-numbered excerpts from the saved workspace, prioritize local traceback locations after failed checks and requested files from blocked handoffs, and reserve space for priority paths. The optional focus can narrow the next milestone, but is not required to repair failed checks. Related files that do not fit are displayed. A model may return no edits and name missing source in its summary; the next automatic export prioritizes those names. Edits to excerpted files must match globally exactly once and be wholly contained in an exported excerpt, including sequential edits to already visible text. Existing whole-file exports remain compatible. All proposals remain isolated, checkpointed, and subject to independent tests. This heuristic is not a full dependency graph or AI architect and does not guarantee that every relevant function fits. Review the prompt and use a smaller profile if the web interface rejects its length.

## Feature-sized external rounds and concise results

The web developer screen defaults to Complete a feature. In this mode the next prompt asks for a coherent end-to-end feature, covering multiple related acceptance criteria, tests and documentation when the exported context permits. The selected model's byte budget, 40-edit limit, exact source validation and independent test requirements remain unchanged. Compact feature packages allow more relevant excerpts per file, prioritize explicitly unfinished work in a successful handoff and prefer actual JavaScript conversation-load call sites. Failed checks always override feature expansion with repair instructions. Focused change or repair remains available. The result screen shows a short next action; expand Development report and test results for the original model summary and check output, and View full patch to inspect proposed changes. Passing checks are not a declaration that the issue is finished; final review remains necessary.

## Gemini 4 Hydrogen — explicitly budgeted paid coding model

The dedicated coding model catalog exposes gemini-4-hydrogen separately from free-listed models when the configured Gemini API key can discover the model and its tool support. It remains hidden from ordinary chat model discovery. Gemini 3.5 Flash-Lite remains the default coding model. Ordinary chat, extension assessment, and coding-model selection reject Hydrogen aliases by canonical model identity, independent of provider namespace. The only permitted identity is the exact gemini provider plus gemini-4-hydrogen model pair, and that pair requires explicit paid-use approval and a bounded per-run budget. Free coding discovery excludes every provider-qualified Hydrogen identity.

Hydrogen requires explicit paid-use approval and a per-run USD budget between $0.01 and $25. Before each inference request, the host performs Google's CountTokens preflight and reserves the counted input plus the maximum 4,096 output tokens at the published rates: USD $1.50 per million input tokens and USD $7.50 per million output tokens. If preflight fails or the reservation exceeds the approved budget, the inference request is blocked. Missing usage telemetry and uncertain request outcomes are charged conservatively and stop further paid inference. Hydrogen is never treated as a free model or selected as an implicit fallback.

CountTokens results must be non-negative JSON integers; booleans, missing
values, strings and fractional values fail preflight. Each inference has one
outstanding reservation. Actual usage can settle only that reservation, and
release or maximum-reservation settlement also requires an active reservation.
Provider usage is not coerced into integers: missing, zero, boolean, fractional
or otherwise malformed telemetry settles the reserved maximum and stops paid
inference. Usage above the reserved input or maximum output marks the budget
overrun and prevents another paid request. Sequential successful requests
settle independently against the same cumulative per-run spending limit.

The configured local quota reference is a planning estimate, not a guarantee of the user's live account quota. Check current limits and billing in Google AI Studio before use.


Workplace-memory retrieval is opt-in per coding run. A message is eligible only when it is saved with structured project_key=my-ai-agent metadata. The composer checkbox is off by default and consumed at the start of a send attempt, before provider, image-capability or image-conversion validation can return; only the captured turn is tagged. Message text, quoted strings and conversation titles never establish project membership. Existing historical messages are not automatically tagged. The project key is client-supplied local organization metadata, not an authorization proof: a client with access to the local API can explicitly submit it. Before results are returned, credential redaction is applied to complete message bodies, titles and query text before excerpt clipping. It covers authorization credentials, escaped quoted assignments, compound vendor/header credential keys, YAML block and continuation scalar nodes (including plain, quoted, literal, folded, explicit-key and malformed quoted-key cases), space/dot/underscore/hyphen separators, bare token/secret and vendor-prefixed credential names with negative-prefix exclusions, anchor/tag properties in either ordering, block- and flow-scalar content masking before anchor discovery, document-scoped nearest-preceding anchor resolution including continuation and block-scalar anchor values, recursive flow-map and flow-sequence traversal for ordinary and alias-based credential keys, exact nested flow-value redaction with alias-target anchor-definition removal while preserving unrelated siblings, fail-closed handling for mismatched flow delimiters, invalid credential-key escapes and ambiguous block-scalar tails, and preservation of legitimate sequence siblings after empty credential block scalars. It also covers common provider formats, AWS secret-key fields, JWT-like values, and complete or unterminated PEM private-key blocks. This remains defense in depth rather than comprehensive secret detection; do not intentionally store credentials in conversations.

GitHub token connection validates request JSON inside the endpoint rather than allowing FastAPI to serialize raw Pydantic `input` values. Malformed JSON, arrays, objects, missing tokens and other invalid shapes receive a generic non-echoing response; valid strings still pass through `SecretStr` and the explicit 20–512 character check.

## Integration acceptance matrix and shared failure classes

The common cross-boundary root cause is allowing data or status from one trust zone to become authority in another. The host, local browser, GitHub, provider APIs, persistent checkpoints, and isolated worker have different trust levels. The controls below keep identity, authorization, source state, and accounting decisions on the trusted side of each boundary.

| Boundary | Shared failure class and required invariant | Adversarial regression entry points |
|---|---|---|
| GitHub credential handling | Malformed or hostile client input, token echo through validation/provider errors, Keychain failure after successful verification, arbitrary API hosts, redirects or ambient proxy settings. Validate and normalize on the host; persist only in macOS Keychain; keep broker URLs fixed; expose fixed errors. | `tests/test_github_credential_validation.py`; `tests/test_github_coding.py` |
| GitHub source and publication | Mutable branch refs, unsafe paths/symlinks, oversized or truncated trees, stale source, issue/branch/commit substitution, untrusted browser verification claims, missing approval or publication/PR race. Pin the exact commit and allowlisted snapshot; bind publication to server checkpoint evidence; require separate publish and draft-PR approvals. | `tests/test_github_coding.py`; `tests/test_coding_routes.py`; `tests/test_coding_external.py` |
| Host/worker separation | Credential or environment inheritance, mounted host paths, worker network access, elevated privileges, unbounded commands, and child processes surviving cancellation. GitHub/provider access stays in the host; worker receives only the selected source snapshot and runs non-root in the restricted container. | `tests/test_terminal_runner.py`; `scripts/smoke_coding_sandbox.py` (opt-in runtime check) |
| Gemini Hydrogen authorization and cost | Alias or provider-namespace bypass, paid model leaking into ordinary chat/free fallback, missing approval, CountTokens failure, stale/duplicate reservation, uncertain request outcome, invalid usage telemetry or overspend. Enforce the canonical provider/model pair and reserve before dispatch; fail closed and stop on uncertain accounting. | `tests/test_gemini_hydrogen.py`; `tests/test_gemini_hydrogen_provider.py`; `tests/test_coding_hydrogen_selection.py`; `tests/test_chat_paid_model_boundary.py`; `tests/test_coding_agent.py` |
| Workplace-memory scope and redaction | Text/title-based membership, unassociated-history projection, attachment leakage, redaction after clipping, malformed YAML/PEM/PGP boundaries, and false Markdown/HTML footers. Use exact message-level project association, minimal SQL projection, complete-field redaction before clipping, and fail-closed structural boundary parsing. | `tests/test_storage_project_memory.py`; `tests/test_workplace_memory.py`; `tests/test_workplace_memory_security.py`; `tests/test_project_memory_ui.py` |
| Coding run, checkpoint and recovery | Stale or substituted checkpoint/source, old passing checks reused for a newer snapshot, false completion claims, cancellation/failure losing the saved checkpoint, or a new run racing an external write. Bind server-side evidence to the exact snapshot and preserve resumable state; external writes remain separately approved. | `tests/test_coding_agent.py`; `tests/test_coding_routes.py`; `tests/test_coding_external.py` |

### Non-goals and validation interpretation

This integration does not provide comprehensive DLP or arbitrary-secret detection, structural isolation from prompt injection in retrieved memory, a trusted Docker engine/kernel against compromise, remote or multi-user worker access, automatic patch application, automatic GitHub merging, or a guarantee of provider billing/quota availability. A passing standard test command is evidence about the tested snapshot, not proof of issue completeness or semantic correctness.

The named `tests/test_*.py` suites are deterministic offline regressions; provider, GitHub API, Keychain and workspace behavior is mocked where the test uses test doubles. CI runs the workplace-memory security suite, regenerates and compares all four repository indexes twice, then runs `scripts/check.py` for the full discovered suite and source syntax. The Docker isolation script, live macOS Keychain behavior, real GitHub read/write, and billed Gemini Hydrogen CountTokens/inference remain separate acceptance checks. Do not report those live checks as passed unless they are explicitly run and their exact environment/result are recorded.


## F-01 — operation-bound approval and replay acceptance

### Current approval data flow (pre-remediation)

- **Start:** `static/coding.js` sends `approved`, `paid_approved`, `paid_budget_usd`, `include_workplace_memory`, model selections, issue, source mode and optional checkpoint to `POST /api/coding/start`. `coding_routes.start` validates paid-model identity, then creates a new random run ID and worker for every accepted request. The shared `LOCK` prevents simultaneous active runs, but a completed request can be replayed as another run. The paid budget and memory opt-in flow into `run_worker` / `run_chain` only after each new run is created.
- **Publish:** the publish checkbox sends `approved=true` to `POST /api/coding/github/publish`. The route derives the latest checkpoint verification and calls `publish_snapshot(issue, revision, files)`, then overwrites `PUBLISHED[checkpoint_id]`. The record binds checkpoint, issue, revision, workspace hash and verification, but the approval itself is not bound to those values and a replay can create another random branch.
- **Draft PR:** a separate checkbox sends `approved=true` to `POST /api/coding/github/pull-request`. The route checks the current `PUBLISHED` record against the checkpoint revision, workspace hash, latest verification and branch, then calls GitHub. These consistency checks and the shared route lock protect the current snapshot, but the approval is reusable and does not carry the branch/commit identity it originally covered. Replacing `PUBLISHED[checkpoint_id]` can therefore change what the same boolean approval would authorize.
- **Frontend lifecycle:** the general approval checkbox is reset when polling sees a finished run; workplace-memory consent is cleared before the start request; publish and draft-PR checkboxes are cleared in their request handlers' `finally` paths. The paid-approved checkbox is not consistently cleared after a run. These resets improve the UI but do not enforce authorization on the server.
- **Concurrency and state:** `LOCK` serializes start, publish, draft-PR and related checkpoint operations in one server process. `RUNS` and `PUBLISHED` are in-memory registries. The lock does not by itself make a completed boolean approval single-use or make a remote GitHub side effect idempotent.

### Acceptance criteria

1. Replace reusable approval booleans on consequential action routes with server-issued operation authorizations. An authorization is bound to an operation name, explicit human-consent event, canonical request parameters and the relevant server-derived source identity.
2. Authorization issuance is idempotent for its consent-request ID: retrying the same consent request and fingerprint returns the same authorization; reusing that consent ID for changed parameters or source state is rejected.
3. Authorization consumption and operation-result recording are atomic under the shared route lock. Concurrent identical requests using one authorization produce at most one worker, one remote branch creation and one draft PR. Replays return only the original operation result; they never start a new operation.
4. A start authorization binds issue, ordered provider/model selections, optional checkpoint identity and workspace hash, source-selection mode and resolved source revision/hash, workplace-memory opt-in, Hydrogen paid-use consent and exact USD budget. A stale or modified request cannot consume it. The default Flash-Lite path stays free and unchanged.
5. Publish authorization binds issue, checkpoint ID, source revision, exact workspace snapshot hash, latest server-derived verification, and the repository default-branch name plus exact ref SHA observed at approval. The approved ref SHA must equal the checkpoint source revision, and both branch identity fields are revalidated before publishing. A stale approval for snapshot A or a changed default branch cannot publish under a different base.
6. Publication is idempotent by immutable snapshot identity. Replaying the same authorization returns the original result; a separate approval for the already-published identical snapshot reuses its branch. A changed snapshot requires fresh publish approval and replaces the current checkpoint publication record, making unused draft-PR authorizations for the prior publication stale.
7. Draft-PR authorization is separate from publish authorization and binds issue, checkpoint, publication identity, branch, commit, exact approved base-branch name and revision, workspace version, latest verification and approved PR summary. It cannot authorize a later publication. Replays return the original PR result and do not create another PR.
8. Preserve the shared route lock, active-run restrictions, checkpoint integrity, exact issue/revision/base/workspace/verification checks, host-side GitHub broker and worker credential/network separation. Preserve PR #161 workplace-memory retrieval/redaction behavior.
9. Clear the paid-approved checkbox after every start attempt/run completion and reset general, workplace-memory, publish and draft-PR one-time consent controls after their associated action. Invalidate pending grants when issue/checkpoint/model/source/memory/paid-budget/token/GitHub connection/publication/summary context changes. Preserve pending request identity only for ambiguous same-request retries, and lock publish/PR approval context during their asynchronous requests. These are defense-in-depth UX controls only.
10. Tests and CI must distinguish deterministic mocked verification from live macOS Keychain, GitHub write, Docker and billed Gemini checks. No live acceptance is inferred from an offline test pass.

### Adversarial regression matrix

| ID | Attack / replay sequence | Required result |
|---|---|---|
| START-01 | Submit an identical start authorization after its first run has completed. | Return the original run ID/result; no second worker, Hydrogen budget or memory retrieval. |
| START-02 | Start with `include_workplace_memory=true`, then replay the same authorization. | Return the original run; no second memory retrieval/transfer. |
| START-03 | Send concurrent identical start requests with one authorization. | Exactly one worker/run is created; all duplicates resolve to the same result. |
| START-04 | Reuse the consent-request ID with a changed model, budget, memory flag, checkpoint or source fingerprint. | Reject; do not issue a new authorization or start a run. |
| CONSENT-01 | Reuse one consent ID across start, publish and draft-PR operations, or after its authorization record expires. | Reject globally; the consent binding remains as a tombstone for the listener lifetime. |
| CONSENT-02 | Fill the authorization registry with live/processing/unexpired replay records or the consent-binding registry with tombstones. | Reject new issuance with 503; never evict a live grant, processing operation, unexpired replay result or prior consent binding. |
| CONSENT-03 | Replay a completed authorization before and after the 24-hour result-replay window. | Return the original result only within 24 hours from completion; reject it afterwards and retain the consent tombstone. |
| PUB-01 | Approve and publish snapshot A, update the same checkpoint ID to snapshot B, then replay A's publish request. | Return only A's original result or reject; B is not published. |
| PUB-02 | Replay a successful publish request for the unchanged snapshot, including a separate same-snapshot approval. | Return/reuse the same branch and commit; do not create another branch. |
| PUB-03 | Publish B with a fresh approval after A. | Publish B under its own immutable publication identity and replace/invalidate the current A publication for that checkpoint. |
| PUB-04 | Rename the repository default branch or advance its ref after publication approval but before publish action. | Reject before any GitHub write; do not substitute the new default branch or revision. |
| PUB-05 | Rename/advance the approved base while blobs, tree or commit objects are being prepared; change it during deterministic reuse or an ambiguous ref-create response; move the visible publication ref after creation. | Revalidate the approved base immediately before visible ref creation and before every success return. Detectable post-write drift fails publication; never delete a ref unless an atomic expected-SHA delete exists (GitHub's ref-delete API does not provide one). |
| PR-01 | Issue a draft-PR approval for publication A, publish B, then submit A's still-unused approval. | Reject as stale (or return only an already-completed PR A result); never open a PR for B. |
| PR-02 | Replay a successful draft-PR request. | Return the original PR result; do not submit another GitHub PR creation request. |
| PR-03 | Rename the repository default branch or advance its ref after PR approval/publication but before draft-PR creation. | Reject and consume the stale grant; revalidate the approved name and revision immediately before the GitHub write; never silently retarget. |
| PR-04 | Return an exact matching existing PR that is closed, merged, open but not draft, or missing/malformed state or draft metadata. | Fail closed without reopening, converting or reporting success; only an exactly matching confirmed open draft may be reused. |
| PR-05 | Return multiple exact PR matches, or a PR whose repository/head/head SHA/base/base SHA differs. | Reject conflicting exact duplicates; never reuse a mismatched PR. Paginate the filtered lookup before deciding that no exact PR exists. |
| BIND-01 | Substitute issue, checkpoint, revision/base SHA, workspace version, verification, branch or commit. | Preserve existing fail-closed 409/422 checks; no GitHub write occurs. |
| CONC-01 | Race start against publish/draft-PR and race duplicate publish/draft-PR requests. | Shared lock and atomic authorization consumption serialize effects; active-run protections remain. |
| UI-01 | Complete or fail a Hydrogen start, memory-enabled start, publish and draft-PR action. | Clear each corresponding one-time consent control; UI state never substitutes for server authorization. |
| UI-02 | Change issue, checkpoint, model, source mode, memory opt-in, paid-use/budget, local token or connected GitHub repository; change the PR summary. | Invalidate the affected pending authorization and approvals. Preserve a pending ID only for a same-request transient retry. |
| CRED-01 | Change GitHub credentials after publish or draft-PR authorization but before the action request. | Serialize the credential mutation and reject/consume the stale remote-action grant; perform no remote write. |



### F-01 implementation and runtime contract

The pre-remediation flow above records the finding's original data path. The current route contract is:

- **Start consent:** the browser sends the complete start parameter set to `POST /api/coding/start/authorize`, including a fresh 32-character `consent_id`, the general approval boolean, selected models, checkpoint ID, source-selection mode, workplace-memory opt-in, and paid-use flag/budget. The host resolves either the authenticated GitHub snapshot or the local committed snapshot, captures its exact revision and content fingerprint, and captures the checkpoint's exact workspace and history fingerprints when one is selected. The returned authorization ID is bound to those request and state fingerprints. `POST /api/coding/start` accepts that ID and the same parameters; it does not accept a reusable approval boolean.
- **Pinned worker input:** start re-reads and compares the current source and checkpoint immediately before consuming the grant. The worker receives the source tuple and checkpoint record captured by the authorization, rather than selecting or reloading a different snapshot after consent. `coding_chain.run_chain` validates the checkpoint identity, revision and approved workspace fingerprint before workplace-memory retrieval or model stages. The approved workplace-memory flag and Hydrogen budget are passed into one worker only.
- **Publish consent:** `POST /api/coding/github/publish/authorize` captures the repository's current default-branch name and exact ref SHA. The SHA must equal the checkpoint's pinned source revision. The grant binds that pair together with issue, checkpoint ID, workspace content hash and latest server-derived verification. `POST /api/coding/github/publish` re-reads the repository default-branch name and ref SHA, compares both to the approved pair, and passes that exact pair to the GitHub broker. The broker independently repeats both checks before writing. A renamed branch, changed default branch or advanced ref consumes/fails the stale grant; no replacement base is inferred.
- **Publication-ref race boundary:** the broker creates blobs, a tree and a commit before creating the visible deterministic branch ref. Those object writes do not publish a branch. For a new ref, deterministic reuse and ambiguous-create recovery, the final success sequence is: finish content, parent, allowlist, mode and full snapshot validation; re-read the repository default-branch name and exact approved base SHA; then re-read the publication branch ref and require the exact intended commit SHA. That publication-ref read is the last remote-state observation before returning success. A mismatch or uncertain read fails closed; the route does not cache success after broker failure. If drift is detected before ref creation, no visible ref is written (unreferenced objects may remain). If drift or a moved branch is detected after ref creation, publication fails and the branch is left untouched. GitHub's Create a Reference API cannot atomically compare the independent default-branch name/SHA while creating a different branch ref. Its Delete a Reference API has no expected-SHA condition, so read-then-delete cleanup could delete a ref another actor replaced; no compensating deletion is attempted. The base can change after its own read and before the final publication-ref read; either ref can move immediately after its observation, and an ABA change/reversion between reads is undetectable. This ordering narrows but does not eliminate cross-reference concurrency.
- **Draft-PR consent and replay:** the PR authorization binds the approved summary and issue/checkpoint parameters to the exact current publication identity, base branch name/revision, workspace version and verification. Replay of the same completed authorization ID returns its saved result for the 24-hour replay window without another broker action. A fresh consent ID is a new authorization event: the route always calls `open_pull_request()`, even when `pull_request_result` is populated, and refreshes that cache only after current remote validation. Existing-PR lookup is paginated (up to 20 pages of 100; a full 20-page result fails closed) and checks repository, head branch/SHA, base repository/branch/SHA, open state, draft flag and merge metadata. After all other identity checks, the broker GETs the individual PR by number as its final PR-state observation and rechecks its full identity and state. The same final GET applies to existing-PR reuse, new PR creation and ambiguous-create recovery. Closed/merged PRs, ready-for-review PRs, incomplete metadata, duplicates and mismatches fail closed; no implicit reopen, replacement or conversion occurs. A change after the final GET remains possible; the observation narrows but cannot eliminate the non-atomic PR-state race.
- **Immutable publication identity:** the current `PUBLISHED[checkpoint_id]` record contains the approved base identity, source revision, deterministic branch/commit, workspace version and verification, plus cached publish and PR results. Both base identity fields are part of the publication fingerprint. Publishing a different snapshot replaces this record and makes unused older PR grants fail their state comparison. A fresh publish consent for an unchanged snapshot clears the same-identity cached `publish_result`, re-enters the broker and reuses the deterministic branch only after complete current-ref and snapshot validation. The cache is restored only after broker success; a broker failure or uncertain final verification cannot leave a prior cached success available as the result of the new consent. The PR result field is a convenience cache, never authority for fresh consent: same-authorization replay uses the grant's saved result, while a new consent re-queries GitHub and only then refreshes the cache.
- **Atomicity and lifetime:** authorization issuance, consumption, current-publication checks, remote effect and result caching are serialized under the existing process-local route lock. Consent IDs are globally unique across start, publish and draft-PR operations. A listener-lifetime tombstone binds each ID to its operation, canonical parameters and source-state fingerprint even after its authorization record is pruned. The bounded 512-record authorization registry never evicts a live grant, a processing operation or an unexpired replay result; unused grants expire after 15 minutes and successful/failed results are retained for 24 hours from completion/failure. The separate 4096-entry consent-binding registry never evicts a tombstone; either registry fails closed with HTTP 503 at capacity. On server restart the process-local grants and tombstones are lost and require new consent; deterministic branch and existing-PR lookup prevent an approved remote GitHub effect from being duplicated by a newly approved identical snapshot.
- **Browser state:** the start, publish and draft-PR controls obtain separate grants and submit only the returned authorization ID to the action endpoint. Pending client request identity is retained only for retries of the same request after ambiguous transport/server failures; changed parameters or source context require a new consent ID. Issue/checkpoint/model/source/memory/paid-budget/local-token/GitHub-connection/publication/summary changes invalidate affected pending grants and approvals. Start, publish and draft-PR attempts consume their one-time approval controls even on early validation failures. Publish and draft-PR handlers lock the full approval context while awaiting authorization and action responses so a concurrent UI change cannot recreate a stale pending ID after its invalidation listener ran. Successful GitHub connect/disconnect operations are also serialized under the backend route lock and advance a credential epoch included in publish and draft-PR fingerprints, invalidating grants issued under a prior credential context. These resets and locks are defense in depth only; the server authorization record is authoritative.

The authorization registry and route lock are process-local, consistent with this local single-listener service. They are not a distributed multi-worker authorization store. Live GitHub, macOS Keychain, Docker and billed Hydrogen checks remain separate from offline regression evidence.

The regression matrix is implemented primarily in `tests/test_coding_routes.py` and `tests/test_github_coding.py`, with frontend response-guard assertions in `tests/test_project_memory_ui.py` and paid-model and memory-chain assertions in their existing focused suites.

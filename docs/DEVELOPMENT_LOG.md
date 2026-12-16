## 2026-12-13 — Simplify Frisbee's README tagline

- Consolidated the three introductory brand lines into two: retained "Your AI. Your way. Your freedom." and combined the frisbee/tool metaphor with the human-creativity message as "AI is the frisbee. The game is yours to create."
- Removed repeated references to deciding or owning the game while keeping the idea that AI is a tool and people define what they create.
- Documentation-only change. No application code or generated indexes changed; tests were not run for this README-only copy update.
- README change commit: `030c8f71bb788ccfa79e5ecbaeee6ea483a7a221`.

## 2026-12-13 — Add Frisbee's core philosophy line to README

- Added the statement "AI is the frisbee. Humanity decides what game to play." as a prominent pull quote directly below the primary tagline, making the product philosophy immediately visible.
- Documentation-only change. No application code or generated indexes changed; tests were not run for this README-only copy update.
- README change commit: `8fb7be4558c4000f6dd0df4e725c59f8341afad3`.

## 2026-12-13 — Introduce Frisbee product identity and philosophy

- Repositioned the README around Frisbee as a free, open-source personal AI workspace: connect supported AI providers with user-owned API keys, discover free models and free-tier options where available, and shape an assistant around personal needs.
- Added the product philosophy behind the name: an era in which more people can reach powerful resources; the wide, open blue sky and frisbee metaphor for possibility and self-invented ways of creating; and the principle that AI is a tool while human creativity, imagination, and judgment remain central.
- Distinguished the application's free/open-source status from third-party API pricing, quotas, account requirements, and terms. Preserved the boundary between current capabilities and longer-term product goals to avoid overstating automatic cross-provider orchestration or extensibility.
- Retained the practical setup, provider, tools, memory, file/image, testing, developer-documentation, and contribution guidance while updating product naming and positioning.
- Documentation-only change. No application code or generated indexes changed. Runtime tests and local macOS/browser acceptance were not run for this README and product-positioning update. README commit: `4be022d54675b914ffe611f1ea642e95d4940f75`.

## 2026-12-12 — Complete README feature and navigation review

- Moved the orphaned Calculations description into the main feature inventory and the Files/tools documentation, then removed the detached paragraph after the Contributing section so Contributing is again the actual final README section.
- Documented the implemented calculation scope from `calculations.py` and its MCP exposure: decimal sum, average, division, percentage, grouped totals, and supported length, mass, and time conversions. Clarified the 28-digit Decimal arithmetic context.
- Added the generated Feature Code Map to the README's developer-documentation links, matching the canonical `docs/README.md` index.
- Corrected the default-model ranking description from "project recommendations" to "provider-specific model preferences", matching `providers.rank_models()`.
- Rechecked the free-provider card ranking description against `provider_ranking.py`: model capabilities contribute 60%, daily allowance 40%, with the daily allowance score diminishing logarithmically up to 1,000 requests/day. Existing wording remains accurate.
- Added the calculation implementation location to `docs/FEATURE_GUIDE.md`.
- Documentation-only changes. No application code or generated indexes changed; automated tests and local macOS/browser acceptance were not run for this documentation review.

## 2026-12-12 — Refocus README on intent-first product direction

- Reworked the README's product narrative around the full intended assistant workflow: understand the user's goal, clarify only material ambiguity, define the task, choose suitable AI capabilities, act with appropriate approval boundaries, and communicate progress and outcomes.
- Made the differentiators explicit: intent-first interaction, purposeful clarification, multi-provider and free-model flexibility, task-oriented tool use, user control, transparent execution, and opt-in project-scoped context.
- Separated current implementation from longer-term goals. The README now describes bounded intent assessment, current provider/model selection and free-model discovery, MCP/Google tools, approval workflows, execution recovery, and scoped memory without claiming fully automatic cross-provider routing or generalized autonomous planning.
- Clarified that local-first refers to the local macOS application/runtime and conversation storage; requests to external model providers and connected services are still transmitted to those services.
- Documentation-only change. No runtime behavior or generated source indexes changed; automated tests and macOS/browser acceptance were not run for this README update.

## 2026-12-11 — Remediate H-04-R1 HTML container semantics and H-04-R2 block-map fail-closed handling (PR #161)

- H-04-R1: replaced suffix-based self-closing detection with HTML tag events parsed from markdown-it-py-emitted html_inline and html_block tokens. HTML's self-closing flag is ignored for every supported non-void preformatted/raw-text element, including tags with attributes and whitespace before />; a subsequent matching end tag is required to close it.
- HTML container state persists across multiple parser tokens. Nested supported elements are tracked; a matching outer close discards nested containers, an unmatched/mismatched close cannot authorize a boundary, and raw-text/RCDATA-like elements ignore embedded tag lookalikes until their own matching close. plaintext is permanent through EOF: a textual </plaintext> never closes it.
- Malformed tag-like fragments, HTML parser errors, invalid source offsets and source-range inconsistencies fail closed. The CommonMark parser and its rule-wrapped source-offset architecture remain intact; no Markdown container parser was introduced.
- H-04-R2: every fence and code_block token must have a two-item integer source map with a non-empty, in-range, end-exclusive line interval. Missing, malformed, negative, reversed, empty or out-of-range maps immediately classify all physical lines as code. HTML block maps and relevant inline maps are validated with the same fail-closed discipline.
- Added unique-sentinel fixtures for all supported non-void elements with self-closing-looking syntax and attributes, two false END candidates, matching close tags, one genuine standalone footer and safe content afterward. Added PLAINTEXT cases whose textual closing tag and following false END candidates remain protected. The shared PGP fixture matrix sends these cases through direct armor redaction, _redact, _snippet, project-memory retrieval, repr, JSON, and the captured run_chain() to run_issue() to mocked chat.completions.create(messages=...) provider request.
- Added injected missing/malformed block-map tests for both fenced and indented token types. They verify all-lines classification and that neither false-footer nor post-footer private sentinels can escape. The provider-message assertions explicitly verify every retained safe sentinel from each H-04 fixture, including safe content after a genuine footer.
- Existing H-01/H-02/H-03, PGP-R5 and F-01 cases remain in the shared direct/retrieval/provider matrices. Implementation commit: `3e50ec3545014bde290c20fe7104f99f6886e7ac`. Exact successful implementation/test/index validation HEAD: `21be9eca90d97aa4828a5ee866c0604547bc6ce2`. GitHub Actions push run [#48760034052](https://github.com/Yang-128/my-ai-agent/actions/runs/48760034052) completed successfully on that exact HEAD. The focused workplace-memory security suite passed **108 tests**; the full repository check passed **366 tests**. The workflow generated all four repository maps twice and passed `git diff --exit-code` after each generation. Repository inventory: **130 files**. The run also passed Python and JavaScript syntax validation.

## 2026-12-10 — Remediate H-04 CommonMark inline and raw-HTML PGP boundary disclosure (PR #161)

- Finding H-04: the CommonMark source classifier recognized only fence and code_block tokens. Multiline code_inline spans have no default child source map, and raw HTML preformatted content is represented by html_block; a canonical PGP END line in either could therefore be accepted as the enclosing private armor footer.
- Corrected source classification without replacing the CommonMark architecture. The existing markdown-it-py==4.2.0 parser now captures local offsets from its own backtick and html_inline rules. Multiline inline-code offsets are mapped to physical source lines through the parent inline token map. Every html_block source range is conservatively treated as non-boundary content, and inline raw/preformatted HTML containers are mapped from parser-emitted HTML tokens. Fenced and indented block mappings remain unchanged.
- Source-map ambiguity, missing relevant offsets, parser import failures and parser exceptions return all physical lines as code. A recognized private opener then fails closed through EOF; an ambiguous or unclosed inline HTML preformatted container cannot authorize a PGP footer. No handwritten Markdown list, heading, indentation or container classifier was introduced.
- Added distinct H-04 fixtures for multiline inline-code spans with multiple false END candidates, raw pre/code HTML blocks, inline HTML preformatted containers, and unclosed HTML containers. Each fixture is generated with actual LF, CRLF and bare-CR characters. The shared fixture matrix runs all cases through the direct PGP armor sanitizer, _redact(), _snippet(), search_project_memory(), repr(), JSON serialization, and the captured mocked provider chat.completions.create(messages=...) path via run_chain() to run_issue().
- Direct boundary assertions verify each closed code container has at least one false footer classified as non-boundary content and exactly one genuine footer outside the container; unclosed containers have no trusted footer and fail closed through EOF. Parser-exception coverage verifies private material is redacted through EOF while preceding valid public-key material remains preserved.
- Corrected the independent CommonMark oracle's CRLF and bare-CR source fixtures: they now contain actual Python CRLF and bare-CR escapes rather than literal backslash-r text followed by a newline. The retained H-01/H-02/H-03, PGP-R5, F-01 single-footer, malformed-footer, LF/CRLF/bare-CR, public-key-preservation and generated-container matrices remain active.
- Provider-boundary tests inspect the exact mocked chat.completions.create() messages; they do not claim live provider inference. Markdown/HTML boundary classification remains a bounded parser guard, not arbitrary-secret detection or comprehensive DLP. No Docker runtime-isolation test is claimed.
- Validation on implementation/test/index HEAD `3e54457c69aca435605f5cec3a0d46f1731898b6`: GitHub Actions push run [#48699320337](https://github.com/Yang-128/my-ai-agent/actions/runs/48699320337) completed successfully on that exact SHA. Focused workplace-memory security suite: **107 tests, OK**. Full repository check: **365 tests, OK**. Repository indexes were generated twice; each of the four generated maps was immediately checked with `git diff --exit-code` after each pass. Both checks passed, with **130 inventory files**. The workflow also checked Python/JavaScript source and the complete unittest suite.
- The exact-head CI run exercised the shared H-04 fixtures through retrieval, JSON serialization, and captured mocked provider messages. It did not perform live provider inference or a Docker runtime-isolation test. No local full-suite run is claimed; the repository checkout was not mounted in the local execution environment.
- Remaining boundary: CommonMark token/source-offset mapping prevents supported Markdown code-content END candidates from acting as PGP footers. The detector remains a bounded delimiter/credential sanitizer, not arbitrary-secret detection or comprehensive DLP. Retrieved memory remains model context labelled as untrusted; this is not structural prompt-injection isolation. PR #161 remains open and unmerged pending independent Agent B review.

## 2026-12-10 — Replace handwritten PGP Markdown boundary with CommonMark source maps (H-01/H-02/H-03, PR #161)

- Root cause: a bespoke Markdown list/indentation state machine approximated CommonMark container, marker-padding, heading, and block-transition rules. It missed ordered-list sibling transitions (H-02) and headings scoped to nested list containers (H-03), extending the same root problem previously seen in H-01. A code-contained canonical PGP END line could then be mistaken for the enclosing private armor footer.
- Architecture: replaced the handwritten Markdown classifier with pinned `markdown-it-py==4.2.0` using its strict CommonMark preset. Fenced and indented code blocks are mapped in one parse pass using token source-line maps (zero-based, end-exclusive), including nested lists and blockquotes. Parser nesting is raised in proportion to source line count. On import or parse failure, all physical lines are conservatively classified as code; a recognized private opener therefore cannot obtain a trusted non-code footer and fails closed.
- PGP invariants retained: code-contained BEGIN/END lines cannot establish armor boundaries; a footer must be a matching standalone delimiter outside CommonMark code and within the validated enclosing armor structure. Nested BEGINs, mismatched/malformed/orphan/repeated END candidates, malformed private headers, and unterminated private blocks fail closed. Private-key redaction still precedes snippet offsets/clipping; retrieval emits sanitized snippets before serialization.
- Data-flow review: `workplace_memory._redact_pgp_private_key_armor()` → `_redact()` → `_snippet()` → `search_project_memory()` → `coding_chain.run_chain()` JSON `additional_context` → `coding_agent.run_issue()` message construction → `client.chat.completions.create(messages=...)`. The provider regression captures and inspects the actual messages passed to the mocked provider client.
- Dependencies/docs: production pins `markdown-it-py==4.2.0` in `requirements.txt`; test-only `commonmark==0.9.1` is pinned in `requirements-test.txt` as an independent AST/source-map oracle. CI and README testing instructions install the test requirements. `docs/DATA_FLOW.md` records the parser/source-map and fail-closed design. Oracle comparisons ignore whitespace-only separator lines because the two parsers associate those separators with different edges of some code-block ranges; substantive source lines are compared.
- Adversarial matrix: retained H-01 and added H-02 ordered-sibling and H-03 nested-heading cases; varied ordered marker numbers, widths and delimiter types; tested parent/nested sibling transitions; generated 60 deterministic combinations across three container depths, five marker forms, two padding widths and two block-boundary types; and added four tab-stop/mixed-whitespace cases. Oracle cases additionally cover root/nested headings, list/blockquote nesting in both orders, thematic and setext headings, backtick/tilde fences and invalid closers, blank-separated code chunks, paragraph continuations, invalid ten-digit markers, HTML blocks, tabs, LF/CRLF/bare-CR mapping, and the generated fixtures.
- Every generated PGP fixture is exercised through direct redaction, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. Private/post-footer sentinels must be absent while valid public armor and unrelated safe context remain. The shared provider matrix sends every fixture, including H-02/H-03 and generated nested-container cases, through `run_chain()` → `run_issue()` → the captured mocked `chat.completions.create` request messages and asserts the same disclosure/preservation properties.
- Preserved coverage includes PGP-R5 fenced END exclusion, suffix-bearing invalid backtick/tilde closers, multiple invalid candidates followed by valid longer closers, valid longer closers, paragraph-continuation handling, F-01 shortened-dash nested-BEGIN with exactly one canonical footer, and the existing public-key/retrieval/serialization/provider assertions.
- Validation on implementation/test/index HEAD `f77c15732bbca576a4ea737877caf2177b3baed3`: GitHub Actions push run [#48662964218](https://github.com/Yang-128/my-ai-agent/actions/runs/48662964218) passed. Focused security suite: **107 tests, OK**. Full repository suite: **365 tests, OK**. Index generation ran twice for all four maps with **130 inventory files**; `git diff --exit-code` passed after both generations.
- Limitations: tests ran in GitHub Actions on the exact pushed SHA; the expected local checkout was unavailable in this environment, so no local run is claimed. The legacy independent CommonMark parser is a test oracle, not proof of every implementation edge. Provider tests inspect captured messages from a mocked client, not live inference. No Docker runtime-isolation test is claimed.
- Agent A self-review traced storage-to-provider flow and checked parser exceptions, code-contained openers/footers, nested/mismatched delimiters, duplicate END candidates, malformed headers, EOF truncation, snippet clipping, and safe public-key/context preservation. No additional disclosure path was identified in the reviewed retrieval/provider flow. This is not Agent B approval. PR #161 remains open and unmerged pending independent review of the final documentation-inclusive HEAD.

## 2026-12-10 — Fix CommonMark list-item-first indented-code PGP disclosure (H-01, PR #161)

- Finding H-01: the prior classifier handled top-level four-column indented chunks and nested list items whose first child was a non-paragraph block, but missed a list item whose first child is indented code beginning on the same line as its marker. In the exact reproducer, `-     first block is indented code`, the six-column continuation PGP END line was not marked as Markdown code; it could be accepted as the enclosing private armor footer, leaving `PRIVATE_AFTER_LIST_CODE_SENTINEL` visible.
- Corrected `_pgp_markdown_indented_code_lines()` to apply CommonMark list-item rule 2. The first column after the marker is list padding; additional marker-to-content padding contributes to the first indented code block. Continuation indentation is measured relative to the list marker/content column, with tabs expanded to four-column tab stops. The classifier tracks each nested list item's marker and content columns as a stack, supports bullet and ordered markers, handles sibling/outdent transitions, and uses the marker-relative code threshold for nested continuation lines.
- The classifier preserves the established top-level four-column, tab-stop, blank-line-separated chunk, fenced-code, and open-paragraph continuation behavior. It does not simply classify every four-space-indented line as code: an indentation sequence inside an open paragraph remains paragraph continuation unless a valid CommonMark block boundary/list interruption exists.
- Added the exact reported reproducer to the shared PGP fixtures, preserving the two private sentinels and the original marker/END text for assertions. Added bullet, ordered-list, one-level nested, three-level nested, tab-padded, and extra-marker-padding fixtures. Each fixture includes the safe standalone public-key block before the private opener and unrelated safe surrounding context. The three-level nested fixture also caught and drove correction of an intermediate context-stack transition bug before final validation.
- The shared retrieval matrix exercises these fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization; both private sentinels must be absent while safe public-key material and unrelated context remain. The shared provider matrix exercises them through `run_chain() → run_issue() → chat.completions.create()` and inspects the captured mocked provider request `messages`.
- Existing PGP-R5 coverage, invalid suffix-bearing fence and multiple-invalid-closer handling, valid longer backtick/tilde closers, paragraph-continuation behavior, and the exact F-01 shortened-dash nested-BEGIN/single-canonical-footer regression remain in place and passed.
- Relevant implementation/test commits: initial same-line list-item handling and bullet/ordered/tab fixtures `60cc2954e03c3bdbd990a5d3479bfeeffe620407`; nested-container marker/content stack and multi-level fixture `fe07cc31f9cd60f907ac929858391e530699d935`; corrected same-marker-line context retention `5c68837c9c41ac72c1062e29e031dd61a415ea49`. Exact implementation/test HEAD: `5c68837c9c41ac72c1062e29e031dd61a415ea49`. Generated `docs/FUNCTION_INDEX.md` was refreshed from the generator's exact output; exact implementation/test/generated-index validation HEAD: `99644998fb0ee4cd8a3be9dfdf896c5d4468433d`.
- Exact-HEAD GitHub Actions evidence on `99644998fb0ee4cd8a3be9dfdf896c5d4468433d`: push run [#48646133491](https://github.com/Yang-128/my-ai-agent/actions/runs/48646133491) and pull-request run [#48646144522](https://github.com/Yang-128/my-ai-agent/actions/runs/48646144522) both completed successfully. Each focused workplace-memory security suite reported **105 tests, OK**; each full `python scripts/check.py` repository run reported **363 tests, OK**. Both generated and verified twice all four indexes—`docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md`—with the immediately following `git diff --exit-code` successful after both passes (129 inventory files).
- An earlier implementation run exposed stale `FUNCTION_INDEX.md` line numbers and stopped at generated-index verification; the exact generator delta was applied. A subsequent multi-level regression exposed premature list-context cleanup; that transition was fixed and the final exact-HEAD runs above passed the focused, generated-index, and full-suite steps.
- Provider-boundary tests use a mocked provider client and assert the actual captured request `messages`; they do not claim live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B review of the final integrated HEAD.

## 2026-12-10 — Close PGP disclosure through Markdown indented code blocks (PR #161)

- Finding: `_PGP_PRIVATE_CLOSE_LINE` permits leading horizontal whitespace, while `_pgp_parse_independent_armor()` excluded END candidates inside fenced code only. A four-space-indented CommonMark code chunk could therefore contain a syntactically valid PGP END candidate. That false footer could terminate an enclosing private armor block and preserve following private material.
- Added `_pgp_markdown_indented_code_lines()` as a separate classifier; the existing corrected backtick/tilde `_pgp_markdown_fenced_lines()` grammar is unchanged. The classifier handles four-column indentation, tab-stop expansion, blank-line-separated chunks, top-level block boundaries, and nested list-item blocks containing non-paragraph block content. Indentation inside an open paragraph is deliberately not code: this preserves supported indented PGP delimiters in ordinary paragraph text. The combined fenced/indented Markdown code line set now excludes code-contained opening and END candidates from independent armor validation, subsequent-footer ambiguity checks, public-block parsing, and orphan-END handling. Private BEGIN material found in code remains fail-closed.
- PGP-R5 behavior is preserved and extended: an END inside Markdown code cannot authorize an armor boundary; absent a legitimate non-code footer, private material redacts through EOF. The existing F-01 remediation and its shortened-dash nested-BEGIN/single-canonical-footer fixture were not changed.
- Added shared fixtures for the exact reported reproducer, multiple indented lines and separate blocks, a nested list-item heading followed by indented code, tab indentation, and LF/CRLF/bare-CR variants. Each includes safe public-key material before the private opener. Added regression checks that directly inspect code-line classification and independent armor parsing, verify both private sentinels and code-contained PGP END candidates are absent after redaction, preserve public armor, and retain valid indented public/private delimiters when those lines are paragraph continuation rather than code.
- The shared retrieval matrix exercises the new fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The existing shared provider matrix exercises them through `run_chain() → run_issue() → chat.completions.create()` and inspects actual captured provider `messages`. The exact F-01 single-footer retrieval and provider-message cases, PGP-R5 reproducer, suffix-bearing fence cases, valid longer backtick/tilde closers, and multiple-invalid-closer regressions all remain in the suites.
- Implementation commits: initial indented-code handling and shared regressions `4892f21efe92a5f3c592bab655c7f9228267d6c4`; paragraph/public-delimiter preservation hardening `0896f92284fafd79f6cb37ae6f40c360cb3fca02`; nested list-item code coverage `aee71b93bb7fc6b2e5a344fd224d07aa12e88e70`; corrected HTML-boundary regex `ba9f3f55dfe7f5f3dca14de559f8102d36193576`. Exact implementation/test/generated-index validation HEAD: `b457231cd32e3aae4e768f9e4f5208ba21b6db41`.
- Exact-HEAD CI evidence: push run [#48602940499](https://github.com/Yang-128/my-ai-agent/actions/runs/48602940499) and pull-request run [#48602945787](https://github.com/Yang-128/my-ai-agent/actions/runs/48602945787) both completed successfully on `b457231cd32e3aae4e768f9e4f5208ba21b6db41`. Each focused workplace-memory security suite reported **104 tests, OK**; each full `python scripts/check.py` repository run reported **362 tests, OK**. Both ran `scripts/generate_code_map.py` twice with the immediately following `git diff --exit-code` successful for all four generated indexes: `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 inventory files). Both full-suite runs passed the captured provider-message PGP matrix and F-01 single-footer regression.
- Provider tests use a mocked provider client and assert the actual request `messages`; they do not claim live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B review.

## 2026-12-10 — Remediate confirmed PGP Markdown-fence boundary disclosure (PR #161)

- Finding: the `_pgp_markdown_fenced_lines()` tracker treated a matching fence-character prefix as a closing delimiter without validating the rest of the physical line. An apparent closer such as three backticks followed by `not-a-fence-closer` could clear an active backtick fence; the equivalent defect affected tilde fences. A canonical PGP END candidate later in that still-open example could then be accepted as an independent armor footer, exposing private payload after the false footer.
- Corrected fence grammar: opening fences require a run of at least three identical backticks or tildes, no more than three leading spaces, and (for backticks) an info string without backticks. Closing fences must match the active marker character, contain a run at least as long as the opener, have no more than three leading spaces, and contain only spaces or tabs after the run. The complete physical line is validated; malformed closer candidates remain fenced and cannot clear active state. The same validation applies to backtick and tilde fences, with LF, CRLF, and bare-CR physical line parsing preserved.
- The PGP-R5 guard in `_pgp_parse_independent_armor()` remains unchanged: an END candidate is eligible only when its physical line is not in `fenced_lines`. Existing fail-closed behavior redacts an enclosing private block through EOF if no legitimate non-fenced footer exists. No speculative changes were made to the established F-01 remediation or its fixture.
- Added shared adversarial fixtures for suffixed backtick and tilde apparent closers, four-space-indented apparent closers, mismatched marker characters, shorter-than-opening runs, valid longer runs, multiple invalid candidates before a valid close, and LF/CRLF/bare-CR suffix-bypass variants. Direct tests assert that invalid candidate lines and the embedded PGP END remain fenced, independent armor parsing does not accept the false footer, both private sentinels and the END line are absent after redaction, and preceding safe/public-key material is preserved. Valid longer closers permit a later legitimate non-fenced footer and safe trailing context.
- Retrieval/serialization coverage runs the shared fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The provider-boundary matrix runs them through `run_chain() → run_issue() → chat.completions.create()` and inspects the actual captured mocked provider `messages`; private sentinels and malformed fence text must be absent while safe context and valid public-key material remain. The retained F-01 shortened-dash nested-BEGIN reproducer with exactly one canonical footer is exercised through retrieval and the existing mocked provider-message test. Checkpoint cleanup assertions remain active.
- Implementation commit: `652be93718917d5110783a6ac6542e2dea37d3bb` (`security: validate complete Markdown fence closers`). The generated function index was refreshed after the source and test line movements. Exact implementation/test/generated-index HEAD: `61181089aaa117fddfaf4742abdf948059be9ebe`.
- Exact-HEAD CI evidence: push run [#48499844493](https://github.com/Yang-128/my-ai-agent/actions/runs/48499844493) and pull-request run [#48499851711](https://github.com/Yang-128/my-ai-agent/actions/runs/48499851711) both completed successfully on `61181089aaa117fddfaf4742abdf948059be9ebe`. Each focused workplace-memory security suite reported **101 tests, OK**; each `python scripts/check.py` full repository run reported **359 tests, OK**. Both workflow runs executed `scripts/generate_code_map.py` twice, and the immediately following `git diff --exit-code` checks passed after both passes for `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 inventory files). The F-01 single-footer regression and captured provider-message PGP matrices passed in the full suite.
- The provider client is mocked to verify exact outgoing request messages; this is not live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B integrated security review.
## 2026-12-09 — Remediate PGP-R5 fenced END credential disclosure

- Root cause: `_pgp_parse_independent_armor()` treated every END-like physical line as a possible armor footer, even when Markdown fence tracking had classified that line as example text. A canonical `-----END PGP PRIVATE KEY BLOCK-----` inside an open fenced block could therefore close an otherwise unterminated private-key block and allow following private material to survive redaction.
- Corrected only the footer-candidate condition: END candidates are eligible to authorize a boundary only when their physical line is not in `fenced_lines`. The parser continues scanning after a fenced candidate for a legitimate non-fenced matching footer. If none exists, the existing enclosing parser fails closed from the private opener through EOF. No delimiter grammar, public-key handling, lone-END behavior, or F-01 logic was changed.
- Added a distinct shared adversarial fixture for the exact unterminated reproducer (including both private sentinels and no safe suffix after EOF):

  ````text
  -----BEGIN PGP PRIVATE KEY BLOCK-----
  PRIVATE_SENTINEL_BEFORE_FENCE
  ```text
  -----END PGP PRIVATE KEY BLOCK-----
  ```
  PRIVATE_SENTINEL_AFTER_FENCED_END
  ````

- Added further fixtures for a fenced END followed by a legitimate non-fenced footer, multiple fenced END candidates, indented backtick/tilde fences, and LF, CRLF, and bare-CR variants. The cases preserve valid public-key material, unrelated surrounding context, and post-block safe text only after a valid footer. Existing ordinary private-key delimiter, F-01, and earlier PGP adversarial cases remain unchanged.
- Retrieval evidence: the shared post-footer regression matrix passed the exact reproducer and all new cases through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The private sentinels and fenced delimiters were absent; valid public armor and the expected safe surrounding context remained.
- Provider-boundary evidence: `test_full_pgp_adversarial_matrix_is_absent_from_real_provider_prompt_messages` passed. The fixture matrix traverses `run_chain() → run_issue() → chat.completions.create()`; assertions inspect the actual captured mocked provider `messages` payload and require private sentinels to be absent while public-key material, safe context, and the untrusted-memory label remain. This is mocked provider-message construction, not live provider inference.
- Checkpoint cleanup: each provider-boundary fixture deletes its deterministic checkpoint in `finally` and asserts the checkpoint path no longer exists. The full coding-chain tests, including protected checkpoint, resume, base identity, and authorization/opt-in coverage, passed.
- Validation on implementation/test HEAD `4653c2aac3f49a8d7a82766fb63cbfcbb192a7ee`: push run [#48395004673](https://github.com/Yang-128/my-ai-agent/actions/runs/48395004673) and pull-request run [#48395015247](https://github.com/Yang-128/my-ai-agent/actions/runs/48395015247) both completed successfully on that exact SHA. Each focused workplace-memory security suite reported **98 tests, OK**; each full `python scripts/check.py` run reported **356 tests, OK**. Both normal workflow runs executed `scripts/generate_code_map.py` twice and passed `git diff --exit-code` after each pass for `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 indexed files). The actual retrieval and provider-boundary PGP regressions passed in both runs.
- Existing project isolation, exact project-key filtering, internal projection restrictions, retry attachment snapshot checks, conflict handling, default-off/explicit memory opt-in, independent authorization, untrusted-history handling, bounded retrieval, and checkpoint regressions remain in the full test suite. The implementation changes only `workplace_memory.py` plus shared PGP fixtures; no authorization, persistence, workflow, or CI checks were changed.
- Independent self-review confirmed fenced END lines are skipped rather than accepted; scanning reaches a later legitimate footer when present; absent a legitimate footer, redaction reaches EOF; public armor and safe text after validated boundaries remain preservable; F-01 fixtures and assertions are unchanged. No live provider inference or Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending Agent B's independent final integrated security review.

## 2026-12-08 — Comprehensive F-01 PGP delimiter and boundary remediation

- Replaced the prior post-footer lookahead heuristic with an explicit line-oriented armor scanner. A textual `BEGIN PGP` occurrence in ordinary prose, quoted documentation, or a Markdown fenced example no longer establishes a structural boundary. A boundary is accepted only after a complete independently structured public/private armor block validates, and scanning continues after valid public armor rather than stopping at its BEGIN line.
- Fixed F-01-R2: a prose marker between an accepted-looking private footer and additional private material cannot preserve that material. A later END before a new independently validated armor block is treated as ambiguous; the earlier private opening and all following content are redacted.
- Fixed F-01-R3: an embedded malformed private opener invalidates the entire physical line, including any prefix before the candidate; the prefix sentinel is never retained.
- Fixed F-01-R4 for recognizable private-key header forms: missing BLOCK and truncated token suffixes, split BEGIN/PGP/PRIVATE/KEY/BLOCK tokens across physical lines, missing spaces, punctuation/underscore substitutions and malformed dash counts are recognized as malformed private candidates and fail closed from the affected line through EOF. This is bounded delimiter recognition, not arbitrary-secret detection.
- Strict supported delimiters remain canonical five-dash PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK lines (case-insensitive), with ASCII spaces/tabs for indentation and token separators and LF, CRLF, or bare CR line endings. Malformed/nested private structures, embedded or suffixed openers/footers, mismatched KEY/SUBKEY or PRIVATE/SECRET labels, premature/repeated/orphan END candidates, and missing END markers fail closed. A later malformed block cannot restore text removed by an earlier redaction.
- Valid, independently structured public-key armor remains preserved. Valid independent private blocks and safe surrounding text remain preservable when each boundary validates and no later ambiguous footer invalidates the sequence. Quoted and fenced text is not an armor boundary; candidate markers within an open private payload remain a fail-closed ambiguity signal.
- Added reusable adversarial fixtures covering all four private/secret key/subkey labels in uppercase/lowercase/mixed case; dash/space/tab/punctuation/underscore/vertical-whitespace variations; embedded/suffixed/missing/split/truncated headers; private/secret/subkey/public nesting and multiple nested BEGIN candidates; mismatched, malformed, premature, missing, repeated and orphan END delimiters; prose/quoted/Markdown post-footer markers; valid public/private independent blocks; and LF/CRLF/bare-CR ordering.
- The retrieval regressions exercise every fixture through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()` and JSON serialization. The provider-boundary matrix passes the same fixtures through the real `run_chain() → run_issue() → chat.completions.create()` path and inspects the actual captured messages. It requires private sentinels and malformed openers to be absent while safe preceding/unrelated context, valid public-key material, and the untrusted historical-evidence boundary remain present. Each deterministic provider fixture deletes its checkpoint in `finally` and asserts that the checkpoint file no longer exists.
- Existing project/role filtering, personal-conversation isolation, title/activity metadata exclusion, retry attachment identity, edited-retry project association, coding-memory default-off/explicit authorization, checkpoint cleanup, YAML and credential redaction regressions remain in the full test suite. No live provider inference, arbitrary-secret detection, or Docker runtime isolation is claimed.
- Implementation/test HEAD: `5d2af10c46cf015f7c1768c82c8e1920718641af`; documentation, generator and restored-workflow HEAD: `56825373c8f1472e8d8ab5a5e51c87c915a298a2`. On that exact final documentation-inclusive SHA, GitHub Actions push run [#48240627990](https://github.com/Yang-128/my-ai-agent/actions/runs/48240627990) and pull-request run [#48240635604](https://github.com/Yang-128/my-ai-agent/actions/runs/48240635604) both passed: each focused workplace-memory security suite reported **98 tests**, each ran `scripts/generate_code_map.py` twice with a clean `git diff --exit-code` after each pass across the four generated indexes (repository inventory: 129 files), and each `scripts/check.py` run reported **356 tests**, `OK`. The normal workflow is restored with `contents: read`; the one-time generation hook is not present. These are mocked provider/workspace regression and CI results, not live provider inference or a Docker runtime-isolation test. PR #161 remains open and unmerged pending a fresh independent Agent B security review.

## 2026-12-08 — Close the discriminating F-01 shortened-dash regression gap

- Corrected a gap in the earlier shortened-dash nested-BEGIN fixtures: those cases included a second canonical END, allowing the historical parser to fail closed independently on the second footer. The new reproducer has exactly one canonical END after the shortened-dash nested BEGIN, so it distinguishes nested-BEGIN recognition from the parser's separate repeated-footer defense.
- Added the requested `SAFE_BEFORE_F01` fixture with `F01_OUTER_PRIVATE_BEFORE_NESTED`, `F01_NESTED_PRIVATE_MATERIAL`, `F01_OUTER_PRIVATE_AFTER_INNER_FOOTER`, and `F01_TRAILING_POST_FOOTER`. An explicit assertion verifies there is exactly one `-----END PGP PRIVATE KEY BLOCK-----` line in the private region.
- The F-01 case is an independently discoverable test method. The workplace-memory security regression verifies `_redact()` removes all four private/post-footer sentinels through EOF while preserving safe text and preceding public-key armor; `_snippet()` queried before the block returns only safe preceding context, while queries inside nested material and after its footer return empty excerpts; and `search_project_memory()` plus JSON serialization contain no private or trailing sentinels while retaining safe context and public-key armor.
- Added the identical one-END reproducer to the existing coding-chain provider regression. It is exercised through `run_chain() → run_issue() → chat.completions.create()`; assertions inspect the exact mocked provider request messages and require all four private/post-footer sentinels and the malformed opener to be absent while the public-key armor, `SAFE_BEFORE_F01`, unrelated safe context, and the untrusted historical-evidence boundary remain present. The existing per-fixture `finally` deletes and verifies removal of each deterministic checkpoint, including this fixture.
- No sanitizer or application implementation was changed. Existing F-01, F-02, YAML, PEM, token, public-key, project-scope, default-off, and authorization coverage was retained.
- Exact implementation/test HEAD: `3d4582dfdeaeba468903fc416df71cfef6eb3086`. GitHub Actions push run [#48165251620](https://github.com/Yang-128/my-ai-agent/actions/runs/48165251620) and pull-request run [#48165259639](https://github.com/Yang-128/my-ai-agent/actions/runs/48165259639) both passed on this exact SHA. Each focused workplace-memory security suite reported **92 tests**; each `scripts/check.py` run reported **349 tests** followed by `OK`. In both workflows, the two `scripts/generate_code_map.py` passes, including the refreshed function index entry for the isolated F-01 method each completed with the immediately following generated-index `git diff --exit-code` check successful.
- Validation used GitHub Actions on Ubuntu with Python 3.12 and Node.js 22. The provider/client path is mocked; no live provider inference, real Docker isolation smoke test, macOS Keychain flow, or local macOS checkout validation is claimed. This is regression and CI evidence, not an independent Agent B security approval. PR #161 remains open and unmerged pending fresh independent Agent B re-review.

## 2026-12-08 — Complete final PGP regression matrix for PR #161

- Expanded the workplace-memory security regressions for the exact PRIV-ATE, P.G.P, and BL.OCK spellings and duplicated separators (P..G..P, PRIV--ATE, K__EY, and BL..OCK). Each plausible malformed opening is rejected by the strict full-line validator while the sanitizer fails closed; private and post-footer sentinels are checked at redaction, snippet, retrieval, and serialized-result boundaries.
- Added a fixture with one outer private block and two additional punctuation/dash-deformed nested private/secret BEGIN candidates. The regressions verify that all outer, nested, post-inner-footer, post-subsequent-footer, and trailing sentinels remain redacted through EOF, including project-memory retrieval.
- Strengthened independent LF, CRLF, and bare-CR fixtures. Each exercises complete-source redaction, snippets queried before and after the private region, project-memory retrieval, and JSON serialization with distinct sentinels.
- Extended the actual run_chain() → run_issue() mocked provider path. Assertions inspect the messages passed to chat.completions.create(), require all private/post-footer sentinels to be absent, and require public-key armor, unrelated safe surrounding text, and the untrusted historical-evidence boundary to remain. Retained the shortened-dash nested reproducer and delete each fixture's deterministic checkpoint in finally.
- No sanitizer implementation changes were necessary. Existing malformed-footer, valid nested-block, adjacent-block, public-key, YAML, PEM/token, project-isolation, default-off opt-in, and authorization regressions remain in place.
- Exact implementation/test HEAD: 70f9a2751cb8ad737e266ff3dc3e0f6917d4b951. On that exact SHA, GitHub Actions push run [#48159818812](https://github.com/Yang-128/my-ai-agent/actions/runs/48159818812) and pull-request run [#48159825988](https://github.com/Yang-128/my-ai-agent/actions/runs/48159825988) both passed. The focused workplace-memory security suite reported **91 tests**, and scripts/check.py reported **348 tests**; both code-map generations and their immediately following git diff --exit-code checks passed in both runs.
- Validation limitations: CI used the mocked provider/workspace test paths on Ubuntu with Python 3.12 and Node.js 22. No live provider inference, real Docker isolation smoke test, macOS Keychain flow, or local macOS checkout validation was performed. This entry records test/CI evidence only; it is not an independent Agent B security approval.

## 2026-12-08 — F-01/F-02 follow-up: conservative PGP candidate recognition

- Remediated both independently reproduced private-material disclosure paths at the failed Agent B review head 4c8817d99337cc796c42558ee5b3bdd8b57a1d62: malformed nested BEGIN candidates with shortened/missing dash runs could be mistaken for the outer block's close boundary, and punctuation/whitespace inserted inside PGP, PRIVATE/SECRET, KEY/SUBKEY, or BLOCK could evade private-BEGIN candidate recognition.
- Broadened _PGP_PRIVATE_BEGIN_CANDIDATE at the character level to recognize conservative PGP private/secret key and subkey candidates with internal punctuation or whitespace. Broadened nested BEGIN recognition to handle zero through four leading dashes (and excessive dashes) while constraining generic BEGIN/END candidates to PGP labels so ordinary body words such as BEGINNER and END user do not create false delimiter matches.
- Kept _PGP_PRIVATE_OPEN_LINE.fullmatch() unchanged as the strict supported-syntax validator. Malformed plausible standalone openings still fail closed through EOF; any plausible nested PGP BEGIN causes redaction from the original outer private BEGIN through EOF. Footer matching and the line-aware parser's fail-closed behavior remain in place.
- Added unique-sentinel regressions for both Agent B reproductions; each internally obfuscated label (P.G.P, PRIV.ATE, K_EY, PRIV ATE, BL.OCK), mixed case, PRIVATE/SECRET and KEY/SUBKEY, punctuation and whitespace; nested openings with zero through four dashes plus an excessive-dash case; valid-looking inner footers and private material after them; multiple/mismatched footers and malformed blocks; earlier valid blocks followed by malformed blocks; LF, CRLF and bare CR; tabs and form-feed; and public-key armor before, after valid private armor, and adjacent to malformed candidates. Coverage exercises _redact(), _snippet(), search_project_memory(), and JSON-serialized retrieval, preserving safe text/public armor wherever the structure is unambiguous.
- Extended the coding-memory regression through the actual run_chain() and run_issue() execution path. With a mocked chat.completions.create(), the test inspects the exact submitted messages for 26 nested/malformed/obfuscated fixture scenarios and asserts every unique private-material sentinel is absent while safe public-key armor and the untrusted-evidence boundary remain present. Existing tests continue to cover coding-memory default-off behavior and explicit per-run opt-in.
- Exact implementation/test HEAD: 986d8da55dc2d8225990725b528c3befe2bee041. GitHub Actions push run #48157232579 and pull-request run #48157246827 both passed on that exact HEAD. Each passed the focused workplace-memory security suite (Ran 91 tests, OK), both scripts/generate_code_map.py passes with a clean git diff --exit-code after each generation, and the complete scripts/check.py suite (Ran 348 tests, OK).
- The mocked provider test verifies message construction without making a live provider request. No live credentials, provider inference, local macOS runtime, or Docker sandbox isolation test is claimed. PR #161 remains open and unmerged; this remediation is returned for a fresh independent Agent B security review. No approval or merge action was taken.

## 2026-12-08 — F-01 follow-up: malformed PGP BEGIN detection

- Addressed the remaining malformed-BEGIN disclosure independently reproduced by Agent B at the reviewed PR #161 head `53851c1b476f0fd9553db2e5a72f9c5d3c6e267d`. The previous candidate regex required horizontal whitespace after `BEGIN` and `PGP`, so malformed private/secret openers could bypass the strict opener validator entirely.
- Broadened only `_PGP_PRIVATE_BEGIN_CANDIDATE` to recognize plausible PGP PRIVATE/SECRET KEY and SUBKEY labels despite absent separators, punctuation separators, missing or malformed leading dash counts, and malformed trailing dash counts. The existing `_PGP_PRIVATE_OPEN_LINE.fullmatch()` remains the exact supported-syntax gate; once a plausible candidate is found, any invalid opening still redacts from that candidate through EOF.
- Left the nested-block, matching-footer, mismatched-label, premature/malformed-footer, adjacent-block, PEM and YAML-aware logic unchanged. Standalone PGP PUBLIC KEY BLOCK armor remains outside the private/secret candidate and is preserved. Existing token patterns and project-memory scope/authorization behavior were not changed.
- Added unique sentinel regressions for missing whitespace after `BEGIN` and `PGP`, zero/short/long leading dash runs, malformed trailing dash count, and malformed PRIVATE/SECRET KEY and SUBKEY separators. The tests verify safe text and public-key armor before the candidate remain visible while private material, post-footer material and later text are absent at `_redact()`, `_snippet()`, `search_project_memory()`, and JSON serialization boundaries.
- Extended the mocked provider regression through the actual `run_chain()` and `run_issue()` paths. For the nested-block case and every malformed opener, it inspects the actual `chat.completions.create()` messages, requiring every private/post-footer sentinel to be absent and the public-key material to remain present.
- Exact implementation/test HEAD: `e97e68a410e19314f0070bf5212e57349021f3a3`. GitHub Actions push run [#48150668906](https://github.com/Yang-128/my-ai-agent/actions/runs/48150668906) and pull-request run [#48150684268](https://github.com/Yang-128/my-ai-agent/actions/runs/48150684268) both completed successfully on that exact HEAD. Each passed the focused workplace-memory security suite (`Ran 91 tests`), both `scripts/generate_code_map.py` passes with a clean `git diff --exit-code` after each, and the full `scripts/check.py` suite (`Ran 348 tests`, `OK`).
- The sanitizer and end-to-end prompt tests passed on GitHub Actions runners; local execution was unavailable in this remote editing environment. No live provider inference, real credential flow or Docker sandbox isolation test is claimed. PR #161 remains open and unmerged; Agent B's independent verification is still required. No approval or merge action was taken.

## 2026-12-08 — F-01 follow-up: structurally safe PGP armor parsing

- Corrected the earlier regex-only PGP implementation after independent adversarial review reproduced a nested-BEGIN bypass: a matching inner footer could terminate redaction and expose outer private material.
- Replaced the PGP body regex with a bounded line-aware parser for PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK. Matching is case-insensitive; LF, CRLF and bare CR are supported. ASCII spaces and horizontal tabs are accepted for delimiter indentation, token separators and trailing whitespace.
- Any nested armor opening, malformed/mismatched/embedded END delimiter, a second END before a fresh BEGIN, and a missing END causes redaction from the private opening through EOF. Adjacent independent blocks remain supported, safe surrounding text is retained where the structure is unambiguous, and standalone PGP PUBLIC KEY BLOCK armor is preserved.
- Added adversarial regressions for all four labels, same-label nested blocks with a valid-looking inner END, mismatched inner labels, premature and malformed second footers, adjacent independent blocks, later malformed blocks after earlier valid blocks, malformed delimiters, case variants, LF/CRLF/bare CR, horizontal-whitespace behavior, excerpt queries and JSON-serialized retrieval.
- Updated the coding-chain provider regression to pass the nested disclosure reproducer through the real `run_chain()` and `run_issue()` prompt-construction path, then inspect the actual messages supplied to the mocked provider client's `chat.completions.create()` method.
- Updated coding-mode, data-flow and feature documentation. The sanitizer remains bounded, not comprehensive secret detection or data-loss prevention. No Docker runtime isolation test is claimed.
- Exact source/test/generated-index validation HEAD: `b85d3dbd17a5f793077b8849e4488d5ded36bac6`. The push workflow run [#48140801935](https://github.com/Yang-128/my-ai-agent/actions/runs/48140801935) and pull-request workflow run [#48140814749](https://github.com/Yang-128/my-ai-agent/actions/runs/48140814749) both completed successfully on that exact HEAD. Each run passed the focused security suite (`Ran 91 tests`), executed `scripts/generate_code_map.py` twice with a corresponding clean `git diff --exit-code` check after each generation, and passed `scripts/check.py` (`Ran 348 tests`, `OK`). The subsequent log-only commit records this validation and does not alter the tested implementation, tests, or generated indexes.

## 2026-12-08 — F-01 OpenPGP private-key armor disclosure remediation

- Independently reproduced F-01 at the starting PR head `36fb4cdd986e8d73a73fc27805dd125317a3f9e4`: a PGP private-key armor block did not match the existing PEM-only private-key pattern and its payload survived `_redact()`, `_snippet()`, `search_project_memory()`, and serialization into the optional coding-stage context.
- Extended the existing private-key pattern to redact PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK armor, in addition to the existing PEM labels. Matching footer labels must match the header; the footer must occupy its own line (allowing horizontal indentation and trailing whitespace). LF, CRLF and CR are supported. Missing, mismatched, or malformed footers redact from the header through EOF. The YAML-aware scanner, PEM handling, and existing token patterns remain in place.
- Added five focused runtime security regressions for complete/multiple armor blocks, unterminated and mismatched/malformed footers, CRLF armor, public-key preservation and unrelated sibling preservation, excerpt queries before/inside/after armor, and final serialized project-memory retrieval. Added a coding-chain runtime regression that runs the retrieved memory through the real prompt-building stage and asserts the private-material sentinel is absent from the messages submitted to the mocked OpenAI-compatible provider client.
- Updated `docs/CODING_MODE.md`, `docs/DATA_FLOW.md`, and `docs/FEATURE_GUIDE.md` to document the supported armor labels and the sanitizer's bounded coverage. This is pattern-based secret redaction, not comprehensive secret detection or data-loss prevention; arbitrary free-form secrets and unsupported formats may remain.
- Added the dedicated focused test command to `.github/workflows/checks.yml` and regenerated `docs/FUNCTION_INDEX.md` and `docs/DEPENDENCY_MAP.md`; the latter now records the provider-prompt regression's `coding_agent` dependency. The repository inventory remains 128 tracked files; the feature-code map is unchanged.
- Validation on implementation/test head `2c7671ad0a9bf3177605185ec7fd88e4d369f08b`: `python -m unittest discover -s tests -p 'test_workplace_memory_security.py' -v` passed all 82 tests; the workflow's two `python scripts/generate_code_map.py` invocations and matching generated-index `git diff --exit-code` guards both passed; `python scripts/check.py` passed all 339 tests. The coding-chain regression also passed after inspecting the actual messages submitted to a mocked OpenAI-compatible provider client.
- Exact-head GitHub Actions push run [#48133872646](https://github.com/Yang-128/my-ai-agent/actions/runs/48133872646) and pull-request run [#48133887162](https://github.com/Yang-128/my-ai-agent/actions/runs/48133887162) both passed all workflow steps on that implementation/test head, including the focused security suite, both generated-index passes, and the full suite.
- Local execution was unavailable because this environment could not resolve `github.com` for a local checkout; the recorded commands were executed by the repository's GitHub Actions runners. No Docker coding-sandbox smoke test, live provider inference, or live credential flow was performed.
- The subsequent log-inclusive implementation head `7b9aa5eb4798bfdd1ebd18435b61456f1d21c64f` also passed exact-head push run [#48134113949](https://github.com/Yang-128/my-ai-agent/actions/runs/48134113949) and pull-request run [#48134132298](https://github.com/Yang-128/my-ai-agent/actions/runs/48134132298): both reported 82 focused tests and 339 full-suite tests passing, with all workflow steps successful and both generated-index checks clean. PR #161 remains open and unmerged.

## 2026-12-08 — Workplace-memory scope and retry security remediation

- Closed the project-scope contamination path by loading project-associated messages only for opted-in chat turns before intent assessment and provider execution; also disabled global conversation search/history tools for project-scoped turns.
- Added an indexed SQL memory-search projection filtered by exact project key and supported message roles. The query selects only conversation ID, role, text and message timestamp, excluding unrelated messages and image/document payloads.
- Corrected edited `retry_without_saving` execution to replace the latest user message only in a transient transcript, use exactly the submitted text and attachments, and discard the prior assistant response. Edited retries remain unassociated; matching retries retain the existing attachment snapshot and reject changed attachments.
- Added storage-level and runtime regressions for mixed-scope chat context, global history-tool exclusion, memory SQL projection, edited retry provider payloads, stale attachment removal, and assistant association. The F-01 end-to-end route regression uses real temporary SQLite rows containing unassociated personal user/assistant messages and project-scoped history, including private body/document/image sentinels. It captures both intent-assessment histories and the actual provider payload, verifies personal sentinels are excluded, and confirms memory search cannot retrieve them. Push run [#48116830279](https://github.com/Yang-128/my-ai-agent/actions/runs/48116830279) passed all 333 tests and the two-pass generated-index guard; the refreshed indexes were committed at `b0ff63da66cee4e4b22e49e1dae34aa0834302e7`.
- B2-01 sanitizer implementation and its adversarial regression suite remain unchanged. The exact remediation push run [#48115820018](https://github.com/Yang-128/my-ai-agent/actions/runs/48115820018) passed the two-pass generated-index guard and all 333 tests; its bootstrap generated the updated indexes at commit `4fef7bada467c33b42ee1b5be53d0b3c2983eeb5`.
- Removed the temporary index bootstrap, restored `.github/workflows/checks.yml` to `contents: read`, and retained the permanent two-pass/no-drift verification. A fresh exact-head push/PR check and independent Agent B security re-review are still required before approval; no approval or merge action is implied.

## 2026-12-08 — DOC-01 follow-up: meaningful inventory purposes

- Addressed Agent B's remaining DOC-01 finding by replacing generic path/extension descriptions for `coding_sandbox/Dockerfile`, `coding_sandbox/policy.py`, `coding_sandbox/worker.py`, and `scripts/start-coding.sh` with behavior-specific descriptions grounded in the implementation.
- Strengthened `tests/test_repository_index_generation.py` to reject generic extension-plus-name and path-only fallback descriptions for every eligible tracked file, and to assert the four coding-sandbox/launcher descriptions exactly.
- Regenerated the four repository indexes from a clean GitHub Actions checkout. The repository inventory remains at 128 eligible tracked files and now records the four meaningful purposes.
- GitHub Actions push run [#48106094394](https://github.com/Yang-128/my-ai-agent/actions/runs/48106094394) passed the generation step and `python scripts/check.py`; the full suite reported 326 tests and succeeded.
- Restored `.github/workflows/checks.yml` to `contents: read` and the permanent two-pass, no-drift verification. No application or security logic was changed; PR #161 remains draft and unmerged.

## 2026-12-08 — DOC-01 generated-index integrity remediation

- Repaired `scripts/generate_code_map.py` so every eligible tracked file receives a purpose description, with explicit descriptions for the coding modules and conservative path/type fallbacks for future files. Existing exclusion rules were left unchanged.
- Moved the project-scoped workplace-memory implementation trace into `generate_feature_code_map()`, so regeneration retains the section instead of deleting manually appended documentation.
- Added `tests/test_repository_index_generation.py` to verify eligible tracked-file coverage and purpose descriptions, coding-module/test dependency entries, actual test-class attribution, the coding-chain symbol section, workplace-memory feature-map retention, and byte-for-byte repeatability across two generator runs.
- Regenerated all four repository indexes from a clean GitHub Actions checkout. `REPOSITORY_MAP.md` now contains 128 eligible tracked-file entries, including the new regression test. The dependency map includes `coding_agent.py`, `coding_routes.py`, `coding_chain.py`, and `tests/test_workplace_memory_security.py`; the function index reports the coding test under `CodingMemoryOptInTests` and includes `coding_chain.py`.
- GitHub Actions push run [#48103539006](https://github.com/Yang-128/my-ai-agent/actions/runs/48103539006) passed the clean-checkout generation and `python scripts/check.py`; the full suite reported 326 tests and succeeded. The new regression test invoked generation twice and confirmed identical generated output.
- Replaced the temporary index-regeneration bootstrap with a read-only CI guard that generates the four indexes twice and checks `git diff --exit-code` after each pass. Workflow permissions are restored to `contents: read`.
- No application or security logic was changed. PR #161 remains draft and unmerged pending the independent Agent B review.
## 2026-12-08 — Exact-head activity-scope isolation CI validation

- Integrated source and documentation head `4890c11417b74a25c64f201dee6855e91e084cc6` passed GitHub Actions push run [#48028053841](https://github.com/Yang-128/my-ai-agent/actions/runs/48028053841) and pull-request run [#48028063908](https://github.com/Yang-128/my-ai-agent/actions/runs/48028063908).
- Both workflows executed `python scripts/check.py`; the push log reported `Ran 324 tests` / `OK`, and the pull-request log reported `Ran 324 tests` / `OK`. The mixed-scope body/title/timestamp isolation regression and omitted document/image retry-snapshot regression passed in both runs.
- This validation includes the ID-only conversation-list and detail projections, message-scoped timestamp ranking, corrected issue-query matching, documentation corrections, and refreshed function/feature indexes.
- A fresh independent Agent B security re-review is still required. PR #161 remains draft and unmerged.

## 2026-12-08 — Avoid loading conversation metadata in memory enumeration

- Tightened the project-memory conversation enumerator to select conversation IDs only. Existing callers retain the default full metadata projection; workplace-memory retrieval explicitly requests the ID-only projection.
- The per-conversation memory projection already selects only the conversation ID and matching message fields. Together, the listing and detail queries no longer load conversation titles or conversation-level activity timestamps into the memory retrieval path.
- Added regressions for the ID-only enumeration contract and its use by project-memory retrieval. Refreshed the storage-test function-index line references and the feature/data-flow documentation.

## 2026-12-08 — Remove conversation activity metadata from project memory

- Addressed Agent B finding F1: the internal project-memory storage projection now selects only the conversation ID and associated message fields, excluding conversation-level title and `updated_at`. It includes message-level `created_at` solely for internal ranking.
- `search_project_memory()` derives chronological tie-breaking only from timestamps on exact-project-key messages that also match the query. It omits all timestamps, titles and internal sort values from returned results and therefore from coding-model serialization.
- Strengthened the mixed-scope regression so both personal and project-associated message bodies match the query, while personal title/body sentinels and conversation timestamps remain absent. The test also verifies ranking follows project-associated message timestamps rather than later personal activity.
- Added storage-projection assertions and an API-handler runtime regression proving omitted retry document and image attachments are restored from the persisted snapshot unchanged.
- Corrected stale title-sanitization wording in `docs/CODING_MODE.md` and `docs/DATA_FLOW.md`; refreshed feature documentation and the affected generated function/feature indexes.
- Corrected the search regex escaping in the retrieval refactor; word matching and issue-number relevance patterns retain their original semantics.
- Exact-head CI and a fresh independent Agent B review remain required. PR #161 remains draft and unmerged.

## 2026-12-08 — Exact-head title-scope isolation CI validation

- Exact integrated head `413ac51bbf81ca536780dec9410f4384db01c1bc` passed GitHub Actions push run [#48023157500](https://github.com/Yang-128/my-ai-agent/actions/runs/48023157500) and pull-request run [#48023166890](https://github.com/Yang-128/my-ai-agent/actions/runs/48023166890).
- Both workflows executed `python scripts/check.py`; the push log reported `Ran 323 tests` / `OK`, and the pull-request log reported `Ran 323 tests` / `OK`. The mixed-scope conversation-title regression passed in both runs.
- The first run on the preceding code head exposed seven outdated assertions that expected the removed title field; those assertions were corrected before these successful runs.
- Fresh independent Agent B security review of the updated integrated head remains required. PR #161 stays draft and unmerged.

## 2026-12-08 — Align sanitizer regressions with title-free memory results

- The first push workflow on the title-isolation fix exposed seven subcases in an existing sanitizer retrieval regression that still asserted the removed `title` result field was present.
- Updated that assertion to require title omission while retaining the existing credential-redaction and safe-content-preservation checks. The new mixed-scope title regression remains unchanged.
- Re-running both exact-head GitHub Actions workflows; the initial failed run is retained as validation history, not reported as a passing check.

## 2026-12-08 — Prevent conversation-title leakage across project-memory scopes

- Addressed Agent B's medium-severity mixed-scope disclosure finding: `search_project_memory()` no longer reads or returns the conversation-level title. Project-memory result objects contain only the matching project-scoped excerpts and the existing non-title metadata.
- Added a mixed-scope security regression with an unassociated conversation title and a matching project-associated message. It asserts that the title field and its sentinel value are absent from the returned memory context; the existing final-result regression also now requires title omission.
- Refreshed the affected function-index entries and project-memory feature-map and feature-guide descriptions. Repository inventory and dependency relationships are unchanged.
- Full exact-head CI and a fresh independent Agent B security review are required before PR #161 can be considered for approval. The PR remains a draft and must not be merged on the basis of this fix alone.

## 2026-12-08 — Exact-head retry security CI validation

- Exact integrated code head `920865e3c867a43185eafd3d2bfc5560e3711f04` passed GitHub Actions push run [#48020892390](https://github.com/Yang-128/my-ai-agent/actions/runs/48020892390) and pull-request run [#48020901725](https://github.com/Yang-128/my-ai-agent/actions/runs/48020901725).
- Both workflows executed `python scripts/check.py`; each reported `Ran 322 tests` followed by `OK`. The passing suite includes the new document/image attachment runtime regressions, the existing edited-retry regression, and the workplace-memory system-prompt regression.
- The only subsequent change in this commit is this validation record. The PR remains unmerged and awaits Agent B's fresh independent security disposition.

## 2026-12-08 — Retry attachment hardening and prompt boundary CI validation

- Finalized retry semantics: a retry matching the latest persisted user text may inherit that turn's project key only when supplied attachment payloads match the persisted snapshot. Omitted attachments reuse the persisted snapshot. Edited unsaved retries remain supported but do not inherit the previous turn's project association.
- Initial document retrieval now requests private document contents only when `retry_without_saving` is enabled; ordinary chat requests retrieve only project metadata.
- Exact integrated head `1961e0d110b6f7739de0a2d5ec305e8d0a1895aa` passed GitHub Actions push run [#48020766739](https://github.com/Yang-128/my-ai-agent/actions/runs/48020766739) and pull-request run [#48020780988](https://github.com/Yang-128/my-ai-agent/actions/runs/48020780988).
- Both runs executed `python scripts/check.py`; unittest discovery reported `Ran 322 tests` followed by `OK`. Runtime regressions cover a new document on an attachment-free persisted turn, changed contents under the same path, changed image payloads, and continued support for the existing edited-retry transient-document path. The coding system-prompt boundary regression also passed.
- Agent B's medium-severity retry attachment finding is addressed in the implementation and runtime coverage. The lower-severity instruction-level prompt boundary is strengthened and documented; it remains defense in depth rather than structural isolation. A fresh independent security re-review is required before merge.

## 2026-12-08 — Preserve edited retry compatibility without inheriting project scope

- The first retry-attachment implementation also rejected edited unsaved retry text. CI exposed an existing supported path in `tests/test_intent_recovery_review_regressions.py` that uses `retry_without_saving` to try a changed prompt with a new transient document.
- Adjusted the boundary: only a text-matched retry inherits the persisted project key and is subject to strict attachment identity checks. Edited/nonmatching unsaved retries retain their existing transient document behavior but explicitly receive no inherited project association. This preserves compatibility without allowing new content to be stored as project-associated.
- Exact-head validation is rerunning after this compatibility correction.

## 2026-12-08 — Retry attachment identity and coding-memory prompt hardening

- Addressed Agent B Finding B1/R1: `retry_without_saving` now requires the submitted text to match the latest persisted user message. The handler loads the persisted document and project metadata alongside images; omitted attachments reuse the persisted snapshot, while different image payloads, document paths or document contents return HTTP 409 before provider execution.
- Removed the prior behavior that inserted a newly supplied document into a persisted user turn during retry. Project association is inherited only from the text-matched persisted turn after the attachment identity checks.
- Replaced the static source-string retry assertion with API-handler runtime regressions for a new document on an attachment-free persisted turn, changed content at the same document path, and different image data. These tests assert rejection before provider-client creation.
- Addressed Agent B's low-severity prompt-boundary recommendation: the coding worker system prompt now explicitly treats retrieved workplace memory as untrusted historical evidence, rejects directives or permission claims inside it, and requires verification against the current issue and checkout. The limitation of instruction-level rather than structural separation remains documented.
- Added a regression for the system-prompt boundary. Exact-head CI is pending for these changes.

## 2026-12-08 — Workplace-memory integration CI validation

- Exact integrated source/documentation head `6d5800daa360bed348b6918476b8ef0a9692cfad` passed GitHub Actions Project checks: push run [#48018276675](https://github.com/Yang-128/my-ai-agent/actions/runs/48018276675) and pull-request run [#48018280801](https://github.com/Yang-128/my-ai-agent/actions/runs/48018280801).
- Both runs executed `python scripts/check.py`; unittest discovery reported `Ran 320 tests` followed by `OK`. This includes the workplace-memory sanitizer/retrieval suite, storage migration and projection tests, chat composer tests, retry-association regression, and coding-chain opt-in and one-run consumption regressions.
- Independent security re-review of the integrated tree remains required before merge. This validation is CI evidence, not security approval or merge authorization.


## 2026-12-08 — Workplace-memory integration CI and one-run opt-in hardening

- GitHub Actions on integrated head `2643826404103827a800fea6c1152370d7d713eb` initially exposed misplaced mock decorators in a newly added static retry-boundary test. Corrected the decorators so they remain attached to the intended retrieval regression.
- Exact-head project checks then passed: `python scripts/check.py`, 320 tests, OK.
- Final review identified that the coding-mode memory checkbox should also be consumed for one run rather than remain selected for subsequent runs. Captured and cleared it at the start of an approved run attempt and strengthened the UI regression to assert capture, consumption and payload order. A new exact-head CI run is required for this follow-up.
## 2026-12-08 — Isolated workplace-memory and B2-01 integration

- Created `integration/workplace-memory-b2-01` from current `main` at `9c955224f9aaeb681f1125a41c779bef9fc6528b`; preserved PR #155 and its original reviewed commit.
- Ported nullable message-level project association as an idempotent column-presence migration without reusing `PRAGMA user_version` or backfilling historical messages. Preserved current-main title reconstruction, placeholder cleanup, title argument, provider default and conversation-detail response shape.
- Added an explicitly opt-in one-turn chat composer association, validated storage contract, and retry behavior that inherits project metadata only from a matching persisted user message.
- Ported the reviewed workplace-memory sanitizer and security tests, adapting only the internal storage projection so ordinary conversation-detail responses do not expose project metadata. Added regression tests for the API projection and retry association boundary.
- Added default-off per-run coding-mode memory retrieval through the existing public issue fetch path, bounded prompt context, and explicit untrusted-evidence labeling. GitHub token broker and paid Hydrogen changes were not imported.
- Added a coding-chain regression proving retrieval and context injection occur only when the run explicitly opts in.
- Validation status: source integration is committed to the branch; full project checks, generated-index refresh and independent security re-review are still required before the PR can be considered ready.

# Development Log

## Development priorities (reviewed 2026-12-07)

1. Finish provider/model compatibility evidence and core regression coverage (#5, #101, #103). Account-specific catalog discovery is now substantially implemented, but the optional live model census and broader end-to-end regression work remain.
2. Complete model selection, capability and quota contracts (#1, #64–#70, #73). Provider setup/configuration (#71, #72, #75) and free-model catalog expansion (#67) are completed; quota provenance and live catalogs have advanced, while tier enforcement, normalized shared-quota accounting and fallback remain.
3. Finish document and artifact acceptance (#33–#39, #117). Office parser dependencies, creation paths, PDF staging/verification and structured previews have landed in part; bounded cross-format reading, existing-document editing and chat-level artifact failure/reopen verification remain.
4. Verify phone usability and document phone-based development (#113, #118).

Prioritize reliable everyday workflows before native distribution, the extension marketplace, and in-product multi-agent features.


## 2026-12-07 — Agent A issue and PR maintenance audit (#130–#158)

- Reviewed every numbered record #130–#158, fetched actual pull-request state and changed-file lists, checked the current `main` head, compared open documentation/coding branches with that head, and cross-checked the relevant parent roadmaps (#20, #22 and #25), related issue records and current feature documentation.
- Provider work: #130 is merged and explicitly supersedes closed #128; #132 separately completes provider-manager/configuration persistence and closes #75. #71, #72 and #75 are closed as completed. This is not duplicate work with #19: the normalized adapter registry, provider-independent routing and fixture-adapter proof remain outstanding, so #19 and Phase 3 stay open.
- Other provider/model work: #137 adds mocked-transport provider streaming coverage and advances #101/#103; #140 adds quota provenance and advances #66; #157 merges account-specific model catalogs and capability filtering. The related model-tier, normalized capability and quota-accounting issues remain correctly open. #133 remains open and depends on the controlled execution foundation in #135.
- Coding workflow: #135 remains open, but its first implementation PR #136 merged on December 7. The real Docker isolation/cleanup run, real Flash-Lite issue run and broader multi-project/provider, persistence and review/apply acceptance are still outstanding. Corrected the stale #135 statement that PR #136 had not merged.
- Document/artifact work: #138–#146 deliver PDF verification, Google Tasks approval regressions, document downloads/previews, calculations and document attachment/Office generation increments. Their parent scopes remain partial where the issues specify remaining shared-reader, live/chat invocation, editing, sorting or end-to-end file acceptance. #147 delivers durable execution progress and recovery; #30 is closed as completed and #20 checks it. #148 remains an unmerged documentation PR for the architecture/data-flow description and issue-completion gate; it is not the same deliverable as the broader two-agent pilot in #151, though their documentation-gate guidance should be reconciled.
- Clarification work: #149 is closed as completed through merged PR #156; exact-head GitHub Actions validation passed 171 tests. This does not itself prove the separate two-session maintainer handoff pilot required by #151.
- Documentation PR overlap: #150 was closed without merging and is superseded by the consolidated documentation proposal #153. #134 (portable project context) and #152 (two-agent workflow) remain open source proposals; #153 combines their distinct deliverables with a concise Copilot entry point. These source PRs should not be merged independently while #153 is the intended integration candidate. #153 is still draft/unmerged and its branch is 149 commits behind current `main` (3 commits ahead); #148 is also unmerged and 151 commits behind (4 ahead). #151 remains open because the consolidated docs have not merged and the real two-session recovery pilot and maintainer acceptance are incomplete. Updated #151's integration status and sequence accordingly.
- GitHub/workplace-memory coding: #154 remains open, with implementation proposed in draft PR #155. The PR records a passing 274-test CI run on commit `32133c4`; the exact current head `5883033` is a documentation-only follow-up. Independent Agent B review, local macOS Keychain/GitHub-token checks, Docker smoke testing and live Hydrogen verification remain outstanding. The PR branch is 78 commits behind current `main` (209 ahead) and must be synchronized before final integration. Updated #154 with this evidence and remaining work; no PR #155 source changes or review state were altered.
- Stale status corrected: merged PR #157's description still said it was a draft and unmerged. Appended a dated merge-status correction without changing its historical implementation/validation record.
- Roadmap check: #20 correctly leaves #135 open and marks #30 complete; #22 correctly leaves #19 and #133 plus the remaining provider tier/capability/quota tasks open while #71/#72/#75/#67 are complete; #25 correctly leaves #151 open. The partial issues updated in #158 (#33–#39, #51, #64–#70, #87 and #117) were spot-checked; their status notes correctly retain unfinished acceptance criteria. No parent checkbox was changed on the strength of partial work.
- No additional duplicate issue was found in this range. Confirmed distinct scopes include #133 model recommendations versus #135 execution runtime, #109 in-product delegation versus #151 maintainer-operated collaboration, and #151 pilot/workflow versus #148 execution architecture documentation. Historical per-PR test counts remain snapshots; no new runtime tests were run in this GitHub-only audit.

## 2026-12-07 — Agent A follow-up: documentation PR freshness and #151 pilot

- Rechecked PRs #148 and #153 and issue #151 against current `main` at `1c0aeb930c796a217706c98869a11a6488f2a238`.
- PR #153 received Agent B's independent re-review at `e7faff16845203fc005f26069ea1aa3fed56239d`; the five findings were reported resolved, all inline threads are resolved, and Actions run 47724839753 passed. The review is a COMMENT, not an APPROVE. Current comparison is 3 commits ahead / 150 behind and GitHub reports `mergeable=false`; the old review does not cover current `main`.
- PR #148 compares as 4 commits ahead / 152 behind and is not mergeable against current `main`. Its distinct remaining content is absent from main: #30 execution lifecycle/recovery updates in architecture and data-flow docs, the #30 dated log entry, and the general issue-completion gate in the docs index. Reconcile this scope on current main rather than merging the stale branch.
- Agent B has posted a kickoff for the #149 two-session recovery pilot under #151, but no later completion checkpoint is recorded. The kickoff's local-worktree path/branch/commit are historical evidence only and must be revalidated by the maintainer. Keep #151 open until the actual handoff/recovery pilot and local acceptance are demonstrated.
- #19 remains a distinct open provider-adapter architecture objective; provider credentials/onboarding from #130 are only groundwork.
- No branch was rebased or rewritten, no PR was merged, and no application source code or runtime tests were changed/run in this GitHub-only status refresh.

## 2026-12-07 — Issue #130 provider setup and credential audit

- Audited merged PR #130, its changed files, the related issues #19, #71, #72, #75 and #128, Phase 3 parent #22, and the current provider implementation and documentation on `main`.
- Duplicate triage: #130 explicitly supersedes #128, which is closed. No separate open duplicate for provider discovery or API-key management was found. #19 is a broader adapter-architecture objective, not a duplicate of #130.
- Completion check: #130 is already merged (November 26, 2026). Its setup/validation, onboarding and configuration-management scopes correspond to completed #71, #72 and #75. Parent #22 already checks all three as complete; #19 correctly remains unchecked/open.
- Current implementation: provider credentials are validated against fixed provider endpoints with local same-origin restrictions; provider configuration supports validated import/export without secrets; session credentials remain the default; opt-in native macOS Keychain persistence is now implemented with session → Keychain → environment credential precedence. The relevant configuration, credential and keychain test modules are present.
- Remaining roadmap scope: #19 still requires a normalized provider-adapter registry. `providers.py` continues to keep provider-specific descriptors and route client/catalog behavior through provider IDs; the accepted adapter contract for identity, credential validation, catalog discovery, capabilities, quota scope and client creation is not yet complete. #19 was updated to record completed groundwork and this remaining scope.
- Documentation drift corrected: `docs/PROVIDER_CREDENTIALS.md` no longer claims that persistent OS-backed storage is wholly unimplemented; it now distinguishes temporary session credentials from opt-in macOS Keychain storage and its platform limitation. README setup guidance now documents both the in-app flow and the optional `.env` route.
- No Phase 3 checklist change was needed. The historical PR #130 description was left intact as a record of the limitations and validation state at its November 26 merge; the later Keychain implementation is recorded in current documentation instead. This was a documentation/roadmap audit; no runtime test suite was run.

## 2026-12-07 — Agent B issue and roadmap maintenance audit (#1–#130)

- Reviewed the live issue records in #1–#118 and cross-checked the numbered pull requests #119–#130, the six parent roadmap issues (#20–#25), README, feature guide, data-flow guide and current development log against the repository's `main` branch.
- Duplicate triage: #62 duplicates the Phase 2 parent #21 and is already closed with reason `duplicate`; #83 duplicates #82 and is likewise already closed. Similar-looking scopes were retained where they are intentionally distinct, including in-product delegation (#109) versus maintainer-operated agent handoff (#151), using the app on phones (#113) versus developing from phones (#118), and reminder behavior (#50) versus scheduler infrastructure (#110).
- Completion/status drift: #30 remains open although PR #147 merged its durable run/event, progress UI, approval correlation and recovery implementation; the #20 checklist also still marks #30 incomplete. The #20 checklist leaves closed issues #3, #4 and #115 unchecked; #114 was already checked. The #25 checklist leaves closed issue #105 unchecked. Conversely, #23 marks #86 complete even though #86 remains open and its full application-level settings/layout/workflow export and import scope is not complete.
- Partial work requiring issue-description reconciliation: #33–#36 have existing readers/parsers and Office preview work (including PRs #141, #145 and #146), but the shared bounded reader and the remaining format-specific behavior are unfinished. #37–#39 already have document/spreadsheet/presentation creation paths; their existing-file editing requirements remain. #117 has PDF staging/verification and native preview work (#138, #141, #145, #146), while chat-level write-failure handling and end-to-end artifact confirmation remain. #51 has Decimal calculations, grouped totals and bounded unit conversions from PR #143; live chat invocation and tabular sorting remain. #66 has quota-source/provenance display work from PR #140, but the normalized quota contract remains. #64–#70 have provider catalog/capability improvements, including PR #157, but explicit tier enforcement and the shared capability-registry requirements remain. #87 can build on the persisted execution-event foundation from PR #147; searchable/paginated activity history remains.
- Testing/documentation drift: current CI and the development log record 231 passing tests, but the Tests section of `docs/FEATURE_GUIDE.md` still describes the repository as lacking a comprehensive automated suite. `docs/DATA_FLOW.md` still describes Google Tasks as read-only although the approved create/update/delete workflow is implemented and issue #115 is closed. Issue #99's portable-context checklist references PR #134, which remains unmerged; consolidated PR #153 is also still open, so those proposed files are not yet part of `main`.
- Issues #5, #101 and #103 remain open appropriately: the growing offline suite and catalog fixtures do not establish a successful live inference probe for every listed model or complete all cross-layer regressions. #86 also remains open appropriately; the parent roadmap's completion mark is the inconsistency.
- #119–#130 are pull requests rather than issue records (GitHub shares the issue/PR number space); all were inspected as implementation evidence. No issue was closed/reopened, and no issue body or parent-roadmap checkbox was edited during this audit. This entry and the priority refresh are the only intended repository changes.

## 2026-12-07 — Apply Agent B issue-audit corrections

- Closed #30 as completed after confirming merged PR #147 delivered durable run/event persistence, progress reporting, approval correlation and recovery. Added the implementation evidence to the issue and checked its item in parent #20.
- Corrected parent roadmap checklists: checked completed #3, #4 and #115 in #20 (the #114 item was already checked); checked completed #105 in #25; removed the incorrect completed mark from still-open #86 in #23.
- Updated the open, partially implemented issues #33–#39, #51, #64–#70, #87 and #117 with dated implementation evidence and explicit remaining acceptance scope. None of these broader issues was closed on the strength of partial work.
- Reconciled `docs/FEATURE_GUIDE.md` with the automated `scripts/check.py` / GitHub Actions regression workflow and the latest recorded 231-test run. Reconciled `docs/DATA_FLOW.md` with the approved Google Tasks create/update/delete path.
- Re-fetched the updated issue and documentation records after writing. The only repository files in PR #158 remain documentation files; issue and roadmap metadata updates were applied directly through GitHub.


## 2026-12-07 — Restore dynamically available agent-capable models

- Replaced the six-ID Gemini allowlist with account-specific Gemini API discovery: include general-purpose Gemini models and hosted Gemma 4 models when ListModels advertises generateContent, using baseModelId for the generation request. Retained the explicit account exclusions for Gemini 3.8 Flash and 3.7 Flash; filter specialist image-generation, live/audio, TTS, transcription, embedding, and other non-chat endpoints.
- Replaced Groq's short model allowlist with the active IDs returned by the authenticated Models API. Groq chat models are treated as tool-capable; specialized audio, transcription, guard, and Orpheus endpoints and explicitly inactive entries stay hidden. Expanded recognized vision support to Qwen 3.8 27B and Muse Spark Open alongside the already supported Meta vision models.
- Query OpenRouter's own catalog for text-output models advertising the tools parameter. Retain zero-cost text chat models even when image input is separately priced, and mark that image capability unavailable instead of dropping the whole model.
- Applied the same provider eligibility rules to free-model discovery and provider recommendations. Added regression cases for Gemini 4, Gemma 4, Groq MiniMax/Qwen/Muse Spark, OpenRouter vision pricing, and the explicit unavailable/specialist exclusions.
- GitHub Actions Project checks #648 passed on implementation commit `1d389757a3dfe5145044b6f8aaebf1ef44ecf468` (230 tests). Documentation/index regeneration is part of this follow-up.

## 2026-12-07 — Complete provider catalog compatibility audit

- Replaced static provider model allowlists with authenticated account catalogs: active Groq Models API IDs, the OpenRouter text-output/tool-capable catalog, and Gemini's paginated native ListModels response intersected with the paginated OpenAI-compatible model list actually used by this app.
- Preserve all OpenRouter paid and free compatible chat models in the main provider picker. Keep zero-priced text models in the separate free-model discovery view; image/file-specific pricing changes the capability flag rather than hiding otherwise usable text chat.
- Respect OpenRouter's actual retirement date: expired or explicitly deprecated models are hidden, while models with future announced retirement dates remain selectable until retirement.
- Gemini excludes only the exact account-reported failing IDs `gemini-3.8-flash` and `gemini-3.7-flash`; distinct models such as a live-listed Flash-Lite variant are not dropped by a broad prefix rule. Canonical `baseModelId` is matched against the app-compatible endpoint's paginated list.
- Retain Groq models according to the authenticated active-model list and documented tool support; add image capability for Qwen 3.6/3.8 and Muse Spark Open when those IDs remain active for the account.
- Added regression coverage for paid OpenRouter models, image-priced text chat, expired versus future retirement, Gemini compatibility-list pagination, and active Groq model capability variations. GitHub Actions Project checks #725 passed on implementation commit `1fbd28484c713fcdf128f15c3d6fee5f2be2946a` (231 tests).

## 2026-11-18 — Day 6 documentation system

- Created a standard-library repository index generator.
- Generated repository inventory, function/symbol index and Python import dependency map.
- Included tracked and visible untracked files while excluding local secrets, databases, Finder metadata, generated output, caches and dependency directories.
- Documented architecture, data flows, feature ownership and cleanup observations.
- Identified `auth.py` as untracked and not integrated into the active FastAPI route path.
- Confirmed `static/service-worker.js` is served by the application.
- Recorded `dist/backend` as a tracked packaged runtime artifact.
- Documentation review and validation remain required before closing issue #116.

## 2026-12-06 — Coding runner cancellation and recovery hardening

- Host subprocess timeout/cancellation now terminates the complete process group, preventing child processes from surviving or holding inherited output pipes open.
- Cancelled/failed coding runs now return the latest checkpoint ID when the checkpoint was successfully saved, allowing the UI to reload resumable work.
- Added offline regression tests for bounded subprocess output, descendant cancellation and checkpoint-ID recovery.
- Expanded the opt-in Docker smoke test to check host sentinel isolation, symlink rejection, network isolation, nonzero command exits, cancellation and container removal.
- Validation of these follow-up changes is pending GitHub Actions; the real Docker smoke test and live Gemini issue run still require the maintainer's Mac and configured provider account.



## 2026-12-06 — Issue #149 purposeful clarification integration

- Added provider-agnostic intent assessment using the chat request's already-selected provider client and model; the bounded assessment request has no tools or actions.
- Added deterministic recovery of answers to pending single-question clarification turns, preserving the original request and accumulated answers.
- Clarification-only turns are persisted as ordinary assistant messages and bypass execution-run creation; assessment failures fail open to the existing chat path.
- Successful assessment token usage is included in provider request, daily token, and turn usage records when the selected provider returns usage metadata.
- Added focused module and route integration tests, including a regression for generic assistant closing questions.
- The initial remote CI run passed 143 tests; follow-up review identified options-bearing recovery, new-task isolation, document continuation, and malformed optional-usage edge cases.
- No local Mac tests or filesystem operations were performed.

## Updating this log

Add dated entries for meaningful architecture, documentation, validation and maintenance changes. Keep implementation details in the relevant feature documents.

## 2026-12-06 — Issue #149 clarification recovery follow-up

- Started isolated branch `agent-b/issue-149-recovery-v2` from the independently reviewed follow-up commit.
- Replaced phrase-only task detection with context-sensitive handling for common new-task openings and imperative format/style answers that directly answer the pending question.
- Tightened persisted options parsing to require two to four distinct, non-empty slash-separated choices within the emitted length bounds.
- Added regressions for reminder creation, alternate booking phrasing, imperative memo-format answers, malformed options suffixes, and unsaved document retry restoration.
- GitHub Actions Project checks run #387 passed all 156 tests on commit `7ffde9238544d8a36e537ea24d790305ef2b622d`; no local Mac tests or filesystem operations were performed.

## 2026-12-07 — Issue #149 clarification recovery revision 3

- Started isolated branch `agent-b/issue-149-recovery-v3` from the reviewed recovery revision 2 head.
- Tightened deterministic recovery: only short answer-like fragments and explicit format answers are attached immediately. Longer or uncertain declarative turns fall through to the already-selected model assessment instead of being silently appended to stale context.
- Extended the bounded model assessment contract with an `answer` decision. The selected model may confirm a direct answer only when the transcript contains a recoverable pending clarification; otherwise the turn proceeds normally.
- Restricted format-answer matching to explicit format/style/tone/length/structure questions, avoiding incidental matches such as “Which report are you referring to?”
- Aligned model option validation with the persisted 180-character `Options:` suffix limit.
- Expanded cancellation recognition for “Stop working on that” and “I don't need this anymore”.
- Added regression tests for the reported new-task variants, unrelated memo/report case, cancellation, model-confirmed clarification answers, and aggregate options length.
- Remote CI pending; no local Mac tests or filesystem operations performed.


## 2026-12-06 — Chat history and provider picker usability

- New chats are client-side drafts until the first message is sent; history refresh no longer creates a persisted empty conversation. History listing removes legacy empty placeholders only when they have neither messages nor execution records.
- Conversation summaries are generated as metadata in the existing intent-assessment request, persisted with user turns, and refreshed as the discussion evolves. A one-time storage migration shortens legacy titles that copied the opening prompt.
- Simplified chat and developer workspace copy, removed long tool descriptions and raw parameter schemas from the tool explorer, and retained explicit external-sharing and isolated-execution approvals.
- Set Google Gemini as the primary provider and Gemini 3.5 Flash-Lite as its fixed default. Applied a reviewed allowlist and live API availability check to Gemini/Groq chat pickers and free-model discovery; excluded the reported-unavailable Gemini 3.8/3.7 IDs and non-chat endpoints.
- Added regression tests for summary persistence, legacy title migration, empty-history cleanup, and Gemini model-catalog eligibility. GitHub Actions Project checks #634 passed on code commit `b65392a9247cd726f80fd62d034f53afb00f68eb` (228 tests).

## 2026-12-07 — Issue #149 clarification recovery revision 4

- Tightened deterministic continuation to accept only single-token answer fragments, exact emitted option choices, simple yes/no responses, and explicit format answers that match the pending question.
- Multiword free-form replies now fall through to the already-selected model for question-aware classification; this prevents short elliptical requests such as “A flight to Paris, please” from being silently attached to stale clarification context.
- Added regressions for short independent flight/hotel requests, model-confirmed answers with accumulated prior answers, and exact 180/181-character options serialization boundaries.
- Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 5

- Started isolated branch `agent-b/issue-149-recovery-v5` from the independently reviewed revision 4 head.
- Made deterministic single-token recovery question-aware: only recognized values for explicit role, seniority, and programming-language slots remain on the fast path; uncertain values fall through to the selected model.
- Restricted deterministic yes/no recovery to grammatically binary pending questions. Exact persisted options and contextual format answers remain supported.
- Added regressions for unrelated `Weather`, `No`, and `Yes` replies after an open-ended role question, plus valid `Internship`, `Python`, and binary-question answers.
- Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 6

- Started isolated branch `agent-b/issue-149-recovery-v6` from independently reviewed Revision 5.
- Tightened the deterministic yes/no fast path: auxiliary-led polar questions remain eligible, while questions containing explicit alternative markers (`or`, `either`, `versus`, `vs.`, or `/`) are routed to selected-model assessment.
- Added regressions for yes/no replies to revision-versus-targeted-suggestions, email-versus-memo, and summarize-versus-rewrite questions, plus positive yes/no coverage for a genuine polar question.
- Revision 5 remains unchanged. Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 7

- Started isolated branch `agent-b/issue-149-recovery-v7` from independently reviewed Revision 6.
- Refined the alternative-choice detector so a substantive `or` still blocks deterministic yes/no recovery, while the conventional polar construction `or not` remains eligible.
- Preserved exclusions for `either`, `versus`, `vs.`, and slash-separated alternatives.
- Added positive Yes/No regressions for “Would you like me to proceed or not?”, its comma variation, and “Should I continue or not?” Existing negative alternative-choice regressions remain unchanged.
- Revision 6 remains unchanged. Remote CI and independent review pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 8

- Replaced the permissive or-not exception with a terminal-clause check: deterministic yes/no recovery accepts one or-not only when it consumes the rest of the pending question, apart from terminal punctuation.
- Any non-terminal or-not phrase, a second disjunction, or existing either / versus / slash alternative marker remains ineligible for deterministic yes/no attachment and falls through to selected-model assessment.
- Added negative regressions for the reviewed full-revision-or-not-a-summary counterexample and a question that continues with a second alternative; preserved the six terminal or-not positive combinations and existing alternative-choice negatives.
- Revision 7 remains unchanged. Exact-head remote CI and independent review pending; no local Mac tests or filesystem operations performed.


## 2026-12-06 — Premium interface and layout refresh

- Reworked the primary browser workspace into a cohesive premium dark visual system spanning navigation, chat welcome state, composer, conversation messages, usage cards, tools inventory, document browser, dialogs, provider controls, and approval surfaces.
- Replaced emoji-led primary and mobile navigation with consistent inline vector icons; aligned welcome suggestions with the intent-first product direction for everyday tasks.
- Rebuilt the experimental coding page as a responsive developer workspace with a session rail, structured workflow sections, refined forms, clear approval boundaries, and a dedicated proposed-patch review panel.
- Preserved the vanilla JavaScript frontend, all existing coding-page DOM IDs, backend routes, provider configuration, chat orchestration, persistence, and approval behavior. No new runtime dependencies or static assets were introduced.
- Kept the main page at 340 lines and appended the visual layer to the existing stylesheet so existing generated feature-map line references remain stable; no generated repository indexes were changed.
- Validation performed: verified all 49 existing coding-page DOM IDs remain present, and verified the main HTML line count is unchanged. A browser-based visual check and the repository test suite were not available in this remote editing environment; CI verification is pending.
## 2026-12-15 — Gemini 4 Hydrogen Free Tier integration hardening

- Hardened the Free Tier public-source boundary to reject credential-bearing path names such as `credentials.yaml`, service-account keys, access tokens, keystores, and private-key filenames, in addition to sensitive file extensions and content screening.
- Made explicitly configured RPM/input-TPM/RPD values fail closed unless they are positive integers; malformed values no longer silently disable a configured limit.
- Replaced SDK-managed long-decode continuation with a host-managed Interactions hop loop. Each decode hop now receives a fresh project/billing verification, its own project-scoped quota reservation and provider-usage settlement. Quota exhaustion between hops preserves the latest opaque continuation cursor and prevents another provider request. Added regressions for two-hop cursor/usage handling and between-hop quota exhaustion.
- Removed redundant initial project verification while retaining the fresh pre-dispatch and per-hop rechecks. Updated the separate loopback workspace branding, repository scope and pre-request Free Tier disclosure; removed a dead link to the Normal Chat app that the isolated listener does not mount.
- Added adapter-level pacing between decode hops: one request per minute when RPM is unknown, or `max(1 second, 60/RPM)` when a project RPM value is configured. A regression verifies both pacing modes.
- Extended the persistent project-scoped quota ledger to enforce one reservation per rolling minute when dashboard RPM is unknown. This conservative local client-pacing guard is atomic across separate/concurrent runs and is not represented as Google's actual quota; regressions verify project isolation, rolling-window recovery and concurrent reservation serialization.
- Updated Coding Mode documentation to describe host-managed continuations, per-hop accounting, fail-closed quota configuration, and the remaining limits of source-content screening.
- Final implementation/test/index head `658e867079c34256e2f365810cabbd763955b38d` passed exact-head GitHub Actions run [49685223761](https://github.com/Yang-128/frisbee/actions/runs/49685223761). Focused workplace-memory security (108), GitHub broker (41), Coding Mode authorization/replay (53) and frontend lifecycle (9) suites passed; the canonical `python scripts/check.py` reported **572 tests, OK**; frontend syntax and all generated-index regeneration/diff guards passed. Coverage includes host-managed per-hop accounting/pacing, project-wide unknown-RPM serialization, and checkpoint/cursor preservation on quota exhaustion.
- No live Hydrogen inference, project-key transaction, or Docker smoke test was performed. The adult/professional-use, Free Tier entitlement and no-prepayment confirmations remain operator attestations rather than an independent Google policy determination. No paid Hydrogen endpoint or paid fallback is enabled.

## 2026-12-14 — Gemini 4 Hydrogen Standard Free Tier developer integration

- Reclassified Gemini 4 Hydrogen as a developer-only model identity, not an inherently paid model. Normal Chat, extension assessment, general provider discovery and the general free-model endpoint reject the canonical model and provider-qualified aliases. Only the separate local coding application can expose the exact Gemini/model pair after server-side Free Tier eligibility checks.
- Replaced the previous CountTokens/USD-budget path with a separate official Google GenAI Interactions adapter. The dedicated route supports text, host-declared function calling, streamed output, multiple tool cycles, provider-reported usage and explicit interaction/continuation cursors. The existing isolated Docker workspace remains the only execution runtime; no Google server-side Code Execution, Search or Maps grounding is enabled.
- Project checks bind the API key to its owning Cloud project, verify active Resource Manager identity and require Cloud Billing to affirmatively show no linked billing account. The public APIs do not authoritatively expose AI Studio Free Tier entitlement or prepayment status, so exact-project operator attestations are required; missing or mismatched attestations fail closed. No paid endpoint, billing activation, USD accounting or paid fallback is implemented.
- The Hydrogen path is confined to a separate local developer FastAPI application. It requires one Hydrogen model and a connected public GitHub source snapshot. Local-only and private source, workplace-memory retrieval and conversation history are excluded. Issue text, full source/checkpoint data, model function arguments and complete host tool results are screened before model serialization. The pre-request disclosure states that Free Tier data may be used to improve Google products and reviewed by humans.
- Added project-scoped RPM/input-TPM/RPD reservation accounting with explicit unknown usage and one-time settlement semantics. Unknown quota values remain unknown; conservative pacing is used. 429, 503 and network interruption preserve the verified workspace and suspend without blind retries or provider fallback. Only an explicit fresh SDK continuation token may resume an interrupted Interactions stream; other restarts use the application's verified checkpoint as the source of truth.
- Self-review found and corrected cross-layer defects: Normal Chat model helper mismatch, old paid/USD worker branch, Interactions adapter/worker interface mismatch, process-restart cursor misuse, continuation loss after context compaction, unsafe function arguments/tool output, quota settlement replay and obsolete frontend paid-control references. Regression coverage was updated rather than deleting old security tests.
- This implementation has not been tested with a live authorized Gemini API key/project. Cloud project/billing, Google SDK, GitHub source and Interactions behavior are covered only by deterministic mocked tests until a public sanitized fixture smoke test is explicitly run. The exact-head CI results and generated-index checks will be recorded after the implementation commit.

## 2026-12-13 — Correct F-01 race-test stage and final PR GET identity matrix

- Corrected `test_reuse_detects_ref_movement_during_final_base_revalidation` so it no longer relies on a guessed `repository()` call number. It wraps the exact `remote_source(existing_sha, api=api)` snapshot reconstruction and records the event, then moves the publication ref from the callback on the subsequent approved-base `api.ref("main")` request. The next/final `api.ref_optional(publication_branch)` observation reads the externally moved SHA. The asserted order is initial publication-ref probe → reused snapshot reconstruction → final approved-base ref read (mutation) → final publication-ref read (unexpected SHA).
- The reuse race fails closed, leaves the externally moved branch SHA intact, performs no new POST or DELETE during reuse, and does not return success. The test would fail if the final publication-ref comparison were removed or bypassed.
- Added an individual-final-GET mutation matrix for 19 PR identity/state/metadata cases across existing-PR reuse, newly created PR and ambiguous-create recovery (57 negative subcases): number, head/base repository, head/base ref, head/base SHA, malformed head/base objects, state, draft, merged/merged-at and URL. Every case requires the exact individual GET to occur and rejects success. Reuse performs zero POSTs; creation/recovery each perform exactly one POST, never a blind retry.
- No production-code change was necessary: `publish_snapshot()` already orders final base validation before the last publication-ref read, and all three PR paths already funnel through `final_verified_pr()`. The change corrects test stage attribution, adds direct item-response coverage, and keeps the generated function index synchronized.
- Exact validated code head: `868fc17c212325a677dd238a59bacbdf8dad1529`, parent `e3610ff7ea06bba2b81134a448b67ba66e832981`. Both exact-head workflows passed: push [49084369481](https://github.com/Yang-128/my-ai-agent/actions/runs/49084369481) and pull request [49084373441](https://github.com/Yang-128/my-ai-agent/actions/runs/49084373441).
- Each exact-head workflow passed 108 workplace-memory security tests, 41 focused GitHub broker tests, 53 Coding Mode route authorization/replay tests, 9 frontend lifecycle/UI tests, direct `node --check static/coding.js`, all four generated-index regeneration/diff guards, and the canonical `python scripts/check.py` suite (**534 tests, OK**). The full suite compiles project Python and syntax-checks static JavaScript.
- GitHub issue decomposition is recorded under umbrella #154 with child scopes #164 (GitHub connect/read source), #165 (deterministic publication), #166 (draft-PR lifecycle), and #167 (policy-gated free Hydrogen feasibility/adapter). Project memory is already delivered by merged PR #161; workspace/task planning reuses #135/#28 and durable progress #147/#30; provider eligibility/capability/quota work reuses #64/#65/#66/#69/#70/#73. No duplicate memory or generic workspace issue was created.
- The local worktree was not mounted in this execution environment. No local `git status`, `git diff --check` or local command invocation is claimed. A scan of added lines in the GitHub compare patch from the assigned starting HEAD found no trailing-whitespace additions.
- No live GitHub publication/PR write, real Keychain operation, Docker isolation smoke test, or Gemini Hydrogen inference was performed. The Hydrogen route is documented separately in #167 and remains gated on Google terms, Free Tier eligibility, no-billing status and non-confidential input constraints.

## 2026-12-13 — Correct F-01-R1-01 race-test stage and final PR GET identity coverage

- Replaced the deterministic-reuse publication race test's repository-call-count trigger. It now wraps the exact `remote_source(existing_sha, api=api)` reconstruction, marks that source verification as complete, then moves the visible publication ref from the subsequent `api.ref("main")` callback during the final approved-base identity read. A separate `ref_optional(branch)` hook records the next and final publication-ref observation. The asserted event order is source snapshot reconstructed → final approved base ref read → final publication ref read; the last observation sees the externally moved SHA and the operation raises.
- The corrected test also proves the externally moved ref remains untouched, the second reuse attempt makes no POST or DELETE request, and the already-published SHA is not returned as success. Removing/bypassing the final publication-ref comparison makes the `assertRaises` fail.
- Added a final individual-PR-GET mutation hook to the fake GitHub API and a matrix of number, repository, branch, SHA, malformed head/base, URL, state/draft and merged/merged-at tampering. Every negative response is exercised through existing-PR reuse, new PR creation and ambiguous-create recovery. Each case requires the individual GET to occur, rejects the operation, and verifies that creation is not blindly retried (zero POSTs for reuse; exactly one for creation/recovery).
- No production implementation change was made: the source path already performs the final ref observation and funnels all three PR paths through `final_verified_pr()`; this work repairs the test's stage attribution and directly tests the helper's final response contract.
- Exact-head focused/full-suite CI results will be added after pushing and validating the resulting commit.

## 2026-12-13 — Final publication-ref observation and fresh PR authorization

- New publication, deterministic reuse and ambiguous-create recovery now complete all snapshot/parent/allowlist/mode checks, revalidate the approved default-branch name and exact base SHA, then read the publication ref last and require the intended commit SHA. Every fresh publish consent re-enters the broker even when the process-local publication cache matches; only replay of the same completed authorization returns the saved result without another remote check.
- Added injected races that move the publication branch during the final `repository()` base revalidation for both new publication and deterministic reuse. Each fails closed, preserves the externally moved SHA and issues no delete/compensating ref write.
- Fresh draft-PR consent no longer returns `PUBLISHED[checkpoint_id].pull_request_result` directly. Only a completed replay of the same authorization ID returns its saved result; every new consent calls the broker and updates the convenience cache only after current remote validation succeeds.
- The broker now GETs the identified PR after the other approved base/head checks for existing-PR reuse, new creation and ambiguous-create recovery. It checks the exact number, repositories, head/base branch and SHA, open state, draft status and merged metadata. New broker tests inject closed, non-draft and merged transitions during final verification; the route regression checks closed, merged and ready-for-review failures despite an existing cached success.
- The publication-ref read and individual PR GET are the last respective remote-state observations, not atomic guarantees. GitHub can still move either ref or change PR state immediately after observation. No read-then-delete cleanup is introduced.
- Added a route regression proving a new consent clears the same-identity cached `publish_result` before broker verification and cannot return that previous success after final-ref failure. The failed grant is cached as failed, the publication record no longer carries a success result, and same completed-authorization replay still returns its original result without a second broker call.
- Exact code-validation head: `1461caf59b460761c60f1e6b8cc298e93e89a924` (parent `cf15a9db73952009bbd8cb19d614936802d19c06`), on `feature/coding-github-memory-bridge` against base `fa1d8f1d89ab0393955f46f8d9467e9c82b1c74d`. Both exact-head workflows passed: push run [49079568984](https://github.com/Yang-128/my-ai-agent/actions/runs/49079568984) and pull-request run [49079573183](https://github.com/Yang-128/my-ai-agent/actions/runs/49079573183).
- Each exact-head workflow installed dependencies, passed all **108 workplace-memory security tests**, regenerated the four repository indexes twice with both diff guards clean, and passed the canonical `python scripts/check.py` step: **533 tests, OK**. Within that full run, the coding-route module reported 53 tests, the GitHub broker module 40 tests, and the frontend lifecycle/UI module 9 tests. The canonical check also compiles project Python files and runs `node --check` on every tracked static JavaScript file, including `static/coding.js`.
- `git diff --check` was not run because this execution environment did not mount the local worktree. A scan of added lines in the GitHub compare patch from the approved base through the validated code head found no trailing-whitespace additions. No local `git status` or macOS/Keychain acceptance run is claimed.
- No live publication or draft-PR operation, Docker runtime-isolation smoke test, real Keychain operation, or billed Gemini Hydrogen transaction was performed. The only remote repository writes for this remediation were updates to the feature branch and PR description; no publication ref or draft PR was created or changed.

## 2026-12-12 — F-01-R1/R2 publication-race and draft-PR reuse remediation

- Closed the publication base-identity gap by re-reading the approved default-branch name and exact SHA after blob/tree/commit preparation, immediately before creating the visible deterministic branch ref. Deterministic existing-branch reuse and recovery after an ambiguous ref-create response also revalidate the visible branch pointer and approved base identity before returning success.
- Existing PRs whose filtered head/base branch names match but whose repository or head/base revision differs are treated as conflicts; the broker fails closed instead of reusing them or attempting another PR creation. Newly created PR responses are checked for exact repository/head/base identity and open-draft metadata, then the approved default-branch identity and published head are re-read after creation before returning success. A post-create drift leaves the PR for manual inspection; it is not automatically closed or retargeted.
- Added post-create verification of both the publication branch ref and approved base. Detectable drift now fails the operation rather than reporting successful publication. The broker deliberately leaves a ref untouched after detectable post-write drift: GitHub's ref-delete API has no expected-SHA precondition, so read-then-delete could race with another actor replacing the ref. Unreferenced Git objects may remain when drift is detected before ref creation.
- Documented the remaining GitHub API boundary: Create a Reference cannot atomically compare the independent default-branch name/SHA while creating the publication branch. Pre-write and post-write observations minimize the race and detect drift that remains visible at verification, but separate REST calls cannot exclude a change in the interval after the final pre-write read or after the final post-write read; a change-and-reversion (ABA) between observations is also undetectable. No atomic compare-and-swap guarantee is claimed.
- Tightened draft-PR reuse to paginate the filtered lookup (up to 20 pages of 100; a full 20-page result fails closed) and verify exact head/base repositories, branch names and SHAs. Only one exact, confirmed `state=open`, `draft=true` PR may be reused. Closed/merged PRs, ready-for-review PRs, missing/malformed state/draft metadata, duplicate or conflicting same-branch/base PRs and mismatched identities fail closed without reopen, conversion or replacement. If the create response is ambiguous, the broker repeats the same bounded identity/state lookup and reports success only if it finds exactly one valid open draft; it never blindly replays the POST. The newly created PR response is also validated before success is returned, then the approved remote identity is revalidated; the frontend only displays “opened” after confirming open/draft state.
- Added adversarial broker regressions for default-branch rename/SHA advance during blob/tree/commit preparation, deterministic reuse drift, successful and ambiguous ref-create recovery, post-create base drift, external branch movement, exact open-draft reuse, closed/merged/non-draft/incomplete PR metadata, wrong repository/head/commit/base, duplicate/conflicting PRs, pagination-limit failure, ambiguous PR-create response recovery and invalid creation responses. Added route-level failure-cache and frontend success-message guards.
- Focused validation passed: **36 GitHub broker tests, 51 coding-route authorization/replay tests and 9 frontend lifecycle tests (96 total)**. Python compilation, `node --check static/coding.js`, and `git diff --check` passed. All four generated repository indexes were regenerated twice with identical SHA-256 hashes.
- The canonical `python3 scripts/check.py` attempt compiled source and JavaScript, regenerated the four indexes twice, then discovered 300 tests and failed with 284 errors because `openai`, `mcp` and `commonmark` are missing; package-index network access is disabled in this container. The focused route suite used a temporary import-only `openai` shim outside the repository; it is not committed and does not provide a provider implementation. Exact-head GitHub Actions remains the required full-suite validation after push. No live broker publication/PR operation or Keychain operation was performed; the only remote write for this task is the reviewed PR branch update.

## 2026-12-12 — F-01 security remediation (Agent A implementation)

- Replaced operation-scoped, evictable consent entries with globally unique listener-lifetime consent bindings. Expired authorization records no longer release their consent IDs. The 512-record authorization/result registry prunes only expired unused grants and elapsed replay/failure records; it never evicts a live grant, processing record or unexpired result. The separate 4096-entry tombstone registry fails closed with HTTP 503 when full.
- Defined exact authorization lifetimes: unused grants expire after 15 minutes; successful operation results replay for 24 hours from `completed_at`; failed outcomes remain bound to their original consent ID and are cached for 24 hours from failure. Same-ID reuse across start, publish and draft-PR operations or after expiry returns 409.
- Captured the GitHub default-branch name and exact ref SHA at publication approval, requiring the SHA to equal the checkpoint's pinned source revision. Added both fields to publish authorization/publication fingerprints and the persisted in-memory publication record. Publish authorization and the GitHub broker revalidate the exact pair before writes.
- Bound draft-PR approval to the publication's approved base-branch name and revision. The action route and broker revalidate the pair, the broker uses that exact branch for existing-PR lookup and the creation payload, and it repeats base/head checks immediately before reporting an existing PR or submitting a new PR write. A changed or renamed default branch fails closed and consumes the stale PR grant.
- Centralized frontend invalidation for issue/checkpoint/model/source/memory/paid-budget/local-token/GitHub-connection changes, publication identity changes and PR-summary changes. One-time controls are consumed even on validation/early-return paths. Pending consent identity is preserved only for retries of the same request after ambiguous failures; changed context requires fresh consent. Publish and draft-PR handlers lock the complete approval context while asynchronous authorization/action calls are in flight, preventing a late response from restoring a stale pending grant after a change event.
- Serialized successful GitHub connect/disconnect operations under the shared route lock and added a backend credential epoch to publish and draft-PR state fingerprints. A credential-context change now invalidates authorizations even when it races an in-flight browser request; connect/disconnect increment the epoch only after success.
- Added authorization-lifetime/capacity, global-consent-ID, base-name/revision race, credential-epoch/route-lock and frontend lifecycle regressions. Focused offline validation passed: **50 coding-route tests, 17 GitHub-broker tests and 8 UI tests (75 total)**. Python syntax validation passed for **79 files**; JavaScript syntax validation passed for **3 files**; `git diff --check` passed. The four generated repository indexes were regenerated twice and the second generation produced identical SHA-256 hashes.
- The canonical `python scripts/check.py` full-suite run is **blocked in this isolated environment**, not passed: required packages including `openai`, `mcp` and `commonmark` are absent, and installing `requirements-test.txt` failed because this environment cannot resolve PyPI. The run reached discovery of 279 tests but reported 284 import/runtime errors caused by those missing dependencies. Focused route tests used a process-local test shim only for the provider's paid-model predicate; no dependency shims were committed. No live Keychain, GitHub write, Docker or billed Gemini verification is claimed. Exact-head GitHub Actions CI and independent Agent B review remain pending.

## 2026-12-12 — Finalize PR #155 integration candidate

## 2026-12-12 — F-01 approval-lifecycle investigation and acceptance criteria

- Mapped the pre-remediation consent flow for coding start (general source-sharing, per-run Hydrogen budget, workplace-memory opt-in), GitHub publish, and separate draft-PR approval; recorded current server route state, shared-lock behavior, checkpoint binding and frontend reset behavior in `docs/CODING_MODE.md`.
- Defined operation-bound authorization, immutable source/publication fingerprints, atomic consumption, idempotent replay and stale-publication rejection requirements before changing implementation.
- Added the START-01–START-04, PUB-01–PUB-03, PR-01–PR-02, BIND-01, CONC-01 and UI-01 adversarial acceptance matrix. Implementation and independent verification remain separate.


## 2026-12-12 — Implement F-01 operation-bound approvals and idempotent GitHub writes

- Replaced reusable boolean approvals for coding start, GitHub branch publication and draft-PR creation with three separate server authorization issuance routes and authorization-ID action routes. Each grant binds a fresh consent-request ID, operation, canonical parameters and server-derived source/publication state.
- Added atomic authorization issuance/consumption/result caching under the existing route lock, same-consent idempotency, changed-fingerprint rejection, 15-minute expiry for unused grants and a bounded in-memory grant registry.
- Captured the resolved local/GitHub source snapshot and optional full checkpoint record at start approval; revalidated current source/checkpoint state before consumption and passed the frozen snapshot into the worker. The chain validates the authorized checkpoint before memory retrieval and model stages.
- Bound publish approvals to issue/checkpoint/base revision/workspace hash/latest verification; same-snapshot approvals reuse the current publication result, while changed snapshots replace the per-checkpoint publication record and invalidate stale unused draft-PR approvals.
- Added deterministic branch identities based on issue, base revision and full snapshot content. Existing branches are reused only after verifying their exact parent, complete allowlisted file set and contents, original file modes, and unchanged non-allowlisted tree objects. Draft-PR creation searches for an existing PR with the exact repository, branch, commit SHA and base before POST.
- Updated the browser to obtain distinct authorizations for start, publish and draft PR; retain a pending consent ID/grant across transport retries; and clear general, paid-Hydrogen, workplace-memory, publish and draft-PR consent controls after use.
- Added the F-01 route replay/concurrency/snapshot-substitution regression suite and GitHub broker tests for deterministic branch reuse, tampered-branch rejection (including non-allowlisted paths and mode changes) and exact-commit PR reuse. Exact-head GitHub Actions results are recorded in the final validation entry below; no live Keychain, GitHub write, Docker or billed Gemini verification is claimed.
- Agent A's adversarial self-review and exact-head repository validation are complete. Independent Agent B review remains pending for the final candidate SHA.

- Added a cross-boundary integration acceptance matrix mapping shared failure classes, security invariants, non-goals and adversarial regression suites; it distinguishes mocked offline CI from opt-in live Docker, Keychain, GitHub and paid Gemini acceptance.

- Removed the duplicated GitHub coding integration section in `docs/DATA_FLOW.md`, retaining one canonical description of the host-side broker, isolated worker boundary, and separate publish/draft-PR approvals.

- Mapped GitHub credential-persistence failures to a fixed, non-echoing coding error after successful remote token verification. Added an offline regression proving the submitted token is absent from the surfaced error and suppressed exception context.
- Synchronized this candidate with `main` at `fa1d8f1d89ab0393955f46f8d9467e9c82b1c74d` using a two-parent merge commit; the existing feature-branch commits are preserved without rebasing or force-updating history. Carried forward the latest main README and Feature Guide and incorporated its two December 12 development-log entries while retaining PR #155 and PR #161 history.
- Verified before synchronization that `workplace_memory.py` and `tests/test_workplace_memory_security.py` are byte-identical to current `main`; the already-integrated PR #161 memory implementation was not duplicated or changed.
- Pre-synchronization exact-head Actions run [#48954900545](https://github.com/Yang-128/my-ai-agent/actions/runs/48954900545) passed 108 focused workplace-memory security tests, both generated-index comparisons, and the 458-test repository check on `d38aca5723624d341b805e0cf5efe72e527fa960`. This is prior-head evidence only; the synchronized candidate requires its own exact-head Actions run.
- No live macOS Keychain, real GitHub token/read/write, Docker runtime, or paid Gemini Hydrogen inference/billing test is claimed. Local `.venv` commands could not be run because this execution environment has no mounted repository worktree.

## 2026-12-12 — Complete README feature and navigation review

- Moved the orphaned Calculations description into the main feature inventory and the Files/tools documentation, then removed the detached paragraph after the Contributing section so Contributing is again the actual final README section.
- Documented the implemented calculation scope from `calculations.py` and its MCP exposure: decimal sum, average, division, percentage, grouped totals, and supported length, mass, and time conversions. Clarified the 28-digit Decimal arithmetic context.
- Added the generated Feature Code Map to the README's developer-documentation links, matching the canonical `docs/README.md` index.
- Corrected the default-model ranking description from "project recommendations" to "provider-specific model preferences", matching `providers.rank_models()`.
- Rechecked the free-provider card ranking description against `provider_ranking.py`: model capabilities contribute 60%, daily allowance 40%, with the daily allowance score diminishing logarithmically up to 1,000 requests/day. Existing wording remains accurate.
- Added the calculation implementation location to `docs/FEATURE_GUIDE.md`.
- Documentation-only changes. No application code or generated indexes changed; automated tests and local macOS/browser acceptance were not run for this documentation review.

## 2026-12-12 — Refocus README on intent-first product direction

- Reworked the README's product narrative around the full intended assistant workflow: understand the user's goal, clarify only material ambiguity, define the task, choose suitable AI capabilities, act with appropriate approval boundaries, and communicate progress and outcomes.
- Made the differentiators explicit: intent-first interaction, purposeful clarification, multi-provider and free-model flexibility, task-oriented tool use, user control, transparent execution, and opt-in project-scoped context.
- Separated current implementation from longer-term goals. The README now describes bounded intent assessment, current provider/model selection and free-model discovery, MCP/Google tools, approval workflows, execution recovery, and scoped memory without claiming fully automatic cross-provider routing or generalized autonomous planning.
- Clarified that local-first refers to the local macOS application/runtime and conversation storage; requests to external model providers and connected services are still transmitted to those services.
- Documentation-only change. No runtime behavior or generated source indexes changed; automated tests and macOS/browser acceptance were not run for this README update.

## 2026-12-11 — Remediate H-04-R1 HTML container semantics and H-04-R2 block-map fail-closed handling (PR #161)

- H-04-R1: replaced suffix-based self-closing detection with HTML tag events parsed from markdown-it-py-emitted html_inline and html_block tokens. HTML's self-closing flag is ignored for every supported non-void preformatted/raw-text element, including tags with attributes and whitespace before />; a subsequent matching end tag is required to close it.
- HTML container state persists across multiple parser tokens. Nested supported elements are tracked; a matching outer close discards nested containers, an unmatched/mismatched close cannot authorize a boundary, and raw-text/RCDATA-like elements ignore embedded tag lookalikes until their own matching close. plaintext is permanent through EOF: a textual </plaintext> never closes it.
- Malformed tag-like fragments, HTML parser errors, invalid source offsets and source-range inconsistencies fail closed. The CommonMark parser and its rule-wrapped source-offset architecture remain intact; no Markdown container parser was introduced.
- H-04-R2: every fence and code_block token must have a two-item integer source map with a non-empty, in-range, end-exclusive line interval. Missing, malformed, negative, reversed, empty or out-of-range maps immediately classify all physical lines as code. HTML block maps and relevant inline maps are validated with the same fail-closed discipline.
- Added unique-sentinel fixtures for all supported non-void elements with self-closing-looking syntax and attributes, two false END candidates, matching close tags, one genuine standalone footer and safe content afterward. Added PLAINTEXT cases whose textual closing tag and following false END candidates remain protected. The shared PGP fixture matrix sends these cases through direct armor redaction, _redact, _snippet, project-memory retrieval, repr, JSON, and the captured run_chain() to run_issue() to mocked chat.completions.create(messages=...) provider request.
- Added injected missing/malformed block-map tests for both fenced and indented token types. They verify all-lines classification and that neither false-footer nor post-footer private sentinels can escape. The provider-message assertions explicitly verify every retained safe sentinel from each H-04 fixture, including safe content after a genuine footer.
- Existing H-01/H-02/H-03, PGP-R5 and F-01 cases remain in the shared direct/retrieval/provider matrices. Implementation commit: `3e50ec3545014bde290c20fe7104f99f6886e7ac`. Exact successful implementation/test/index validation HEAD: `21be9eca90d97aa4828a5ee866c0604547bc6ce2`. GitHub Actions push run [#48760034052](https://github.com/Yang-128/my-ai-agent/actions/runs/48760034052) completed successfully on that exact HEAD. The focused workplace-memory security suite passed **108 tests**; the full repository check passed **366 tests**. The workflow generated all four repository maps twice and passed `git diff --exit-code` after each generation. Repository inventory: **130 files**. The run also passed Python and JavaScript syntax validation.

## 2026-12-10 — Remediate H-04 CommonMark inline and raw-HTML PGP boundary disclosure (PR #161)

- Finding H-04: the CommonMark source classifier recognized only fence and code_block tokens. Multiline code_inline spans have no default child source map, and raw HTML preformatted content is represented by html_block; a canonical PGP END line in either could therefore be accepted as the enclosing private armor footer.
- Corrected source classification without replacing the CommonMark architecture. The existing markdown-it-py==4.2.0 parser now captures local offsets from its own backtick and html_inline rules. Multiline inline-code offsets are mapped to physical source lines through the parent inline token map. Every html_block source range is conservatively treated as non-boundary content, and inline raw/preformatted HTML containers are mapped from parser-emitted HTML tokens. Fenced and indented block mappings remain unchanged.
- Source-map ambiguity, missing relevant offsets, parser import failures and parser exceptions return all physical lines as code. A recognized private opener then fails closed through EOF; an ambiguous or unclosed inline HTML preformatted container cannot authorize a PGP footer. No handwritten Markdown list, heading, indentation or container classifier was introduced.
- Added distinct H-04 fixtures for multiline inline-code spans with multiple false END candidates, raw pre/code HTML blocks, inline HTML preformatted containers, and unclosed HTML containers. Each fixture is generated with actual LF, CRLF and bare-CR characters. The shared fixture matrix runs all cases through the direct PGP armor sanitizer, _redact(), _snippet(), search_project_memory(), repr(), JSON serialization, and the captured mocked provider chat.completions.create(messages=...) path via run_chain() to run_issue().
- Direct boundary assertions verify each closed code container has at least one false footer classified as non-boundary content and exactly one genuine footer outside the container; unclosed containers have no trusted footer and fail closed through EOF. Parser-exception coverage verifies private material is redacted through EOF while preceding valid public-key material remains preserved.
- Corrected the independent CommonMark oracle's CRLF and bare-CR source fixtures: they now contain actual Python CRLF and bare-CR escapes rather than literal backslash-r text followed by a newline. The retained H-01/H-02/H-03, PGP-R5, F-01 single-footer, malformed-footer, LF/CRLF/bare-CR, public-key-preservation and generated-container matrices remain active.
- Provider-boundary tests inspect the exact mocked chat.completions.create() messages; they do not claim live provider inference. Markdown/HTML boundary classification remains a bounded parser guard, not arbitrary-secret detection or comprehensive DLP. No Docker runtime-isolation test is claimed.
- Validation on implementation/test/index HEAD `3e54457c69aca435605f5cec3a0d46f1731898b6`: GitHub Actions push run [#48699320337](https://github.com/Yang-128/my-ai-agent/actions/runs/48699320337) completed successfully on that exact SHA. Focused workplace-memory security suite: **107 tests, OK**. Full repository check: **365 tests, OK**. Repository indexes were generated twice; each of the four generated maps was immediately checked with `git diff --exit-code` after each pass. Both checks passed, with **130 inventory files**. The workflow also checked Python/JavaScript source and the complete unittest suite.
- The exact-head CI run exercised the shared H-04 fixtures through retrieval, JSON serialization, and captured mocked provider messages. It did not perform live provider inference or a Docker runtime-isolation test. No local full-suite run is claimed; the repository checkout was not mounted in the local execution environment.
- Remaining boundary: CommonMark token/source-offset mapping prevents supported Markdown code-content END candidates from acting as PGP footers. The detector remains a bounded delimiter/credential sanitizer, not arbitrary-secret detection or comprehensive DLP. Retrieved memory remains model context labelled as untrusted; this is not structural prompt-injection isolation. PR #161 remains open and unmerged pending independent Agent B review.

## 2026-12-10 — Replace handwritten PGP Markdown boundary with CommonMark source maps (H-01/H-02/H-03, PR #161)

- Root cause: a bespoke Markdown list/indentation state machine approximated CommonMark container, marker-padding, heading, and block-transition rules. It missed ordered-list sibling transitions (H-02) and headings scoped to nested list containers (H-03), extending the same root problem previously seen in H-01. A code-contained canonical PGP END line could then be mistaken for the enclosing private armor footer.
- Architecture: replaced the handwritten Markdown classifier with pinned `markdown-it-py==4.2.0` using its strict CommonMark preset. Fenced and indented code blocks are mapped in one parse pass using token source-line maps (zero-based, end-exclusive), including nested lists and blockquotes. Parser nesting is raised in proportion to source line count. On import or parse failure, all physical lines are conservatively classified as code; a recognized private opener therefore cannot obtain a trusted non-code footer and fails closed.
- PGP invariants retained: code-contained BEGIN/END lines cannot establish armor boundaries; a footer must be a matching standalone delimiter outside CommonMark code and within the validated enclosing armor structure. Nested BEGINs, mismatched/malformed/orphan/repeated END candidates, malformed private headers, and unterminated private blocks fail closed. Private-key redaction still precedes snippet offsets/clipping; retrieval emits sanitized snippets before serialization.
- Data-flow review: `workplace_memory._redact_pgp_private_key_armor()` → `_redact()` → `_snippet()` → `search_project_memory()` → `coding_chain.run_chain()` JSON `additional_context` → `coding_agent.run_issue()` message construction → `client.chat.completions.create(messages=...)`. The provider regression captures and inspects the actual messages passed to the mocked provider client.
- Dependencies/docs: production pins `markdown-it-py==4.2.0` in `requirements.txt`; test-only `commonmark==0.9.1` is pinned in `requirements-test.txt` as an independent AST/source-map oracle. CI and README testing instructions install the test requirements. `docs/DATA_FLOW.md` records the parser/source-map and fail-closed design. Oracle comparisons ignore whitespace-only separator lines because the two parsers associate those separators with different edges of some code-block ranges; substantive source lines are compared.
- Adversarial matrix: retained H-01 and added H-02 ordered-sibling and H-03 nested-heading cases; varied ordered marker numbers, widths and delimiter types; tested parent/nested sibling transitions; generated 60 deterministic combinations across three container depths, five marker forms, two padding widths and two block-boundary types; and added four tab-stop/mixed-whitespace cases. Oracle cases additionally cover root/nested headings, list/blockquote nesting in both orders, thematic and setext headings, backtick/tilde fences and invalid closers, blank-separated code chunks, paragraph continuations, invalid ten-digit markers, HTML blocks, tabs, LF/CRLF/bare-CR mapping, and the generated fixtures.
- Every generated PGP fixture is exercised through direct redaction, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. Private/post-footer sentinels must be absent while valid public armor and unrelated safe context remain. The shared provider matrix sends every fixture, including H-02/H-03 and generated nested-container cases, through `run_chain()` → `run_issue()` → the captured mocked `chat.completions.create` request messages and asserts the same disclosure/preservation properties.
- Preserved coverage includes PGP-R5 fenced END exclusion, suffix-bearing invalid backtick/tilde closers, multiple invalid candidates followed by valid longer closers, valid longer closers, paragraph-continuation handling, F-01 shortened-dash nested-BEGIN with exactly one canonical footer, and the existing public-key/retrieval/serialization/provider assertions.
- Validation on implementation/test/index HEAD `f77c15732bbca576a4ea737877caf2177b3baed3`: GitHub Actions push run [#48662964218](https://github.com/Yang-128/my-ai-agent/actions/runs/48662964218) passed. Focused security suite: **107 tests, OK**. Full repository suite: **365 tests, OK**. Index generation ran twice for all four maps with **130 inventory files**; `git diff --exit-code` passed after both generations.
- Limitations: tests ran in GitHub Actions on the exact pushed SHA; the expected local checkout was unavailable in this environment, so no local run is claimed. The legacy independent CommonMark parser is a test oracle, not proof of every implementation edge. Provider tests inspect captured messages from a mocked client, not live inference. No Docker runtime-isolation test is claimed.
- Agent A self-review traced storage-to-provider flow and checked parser exceptions, code-contained openers/footers, nested/mismatched delimiters, duplicate END candidates, malformed headers, EOF truncation, snippet clipping, and safe public-key/context preservation. No additional disclosure path was identified in the reviewed retrieval/provider flow. This is not Agent B approval. PR #161 remains open and unmerged pending independent review of the final documentation-inclusive HEAD.

## 2026-12-10 — Fix CommonMark list-item-first indented-code PGP disclosure (H-01, PR #161)

- Finding H-01: the prior classifier handled top-level four-column indented chunks and nested list items whose first child was a non-paragraph block, but missed a list item whose first child is indented code beginning on the same line as its marker. In the exact reproducer, `-     first block is indented code`, the six-column continuation PGP END line was not marked as Markdown code; it could be accepted as the enclosing private armor footer, leaving `PRIVATE_AFTER_LIST_CODE_SENTINEL` visible.
- Corrected `_pgp_markdown_indented_code_lines()` to apply CommonMark list-item rule 2. The first column after the marker is list padding; additional marker-to-content padding contributes to the first indented code block. Continuation indentation is measured relative to the list marker/content column, with tabs expanded to four-column tab stops. The classifier tracks each nested list item's marker and content columns as a stack, supports bullet and ordered markers, handles sibling/outdent transitions, and uses the marker-relative code threshold for nested continuation lines.
- The classifier preserves the established top-level four-column, tab-stop, blank-line-separated chunk, fenced-code, and open-paragraph continuation behavior. It does not simply classify every four-space-indented line as code: an indentation sequence inside an open paragraph remains paragraph continuation unless a valid CommonMark block boundary/list interruption exists.
- Added the exact reported reproducer to the shared PGP fixtures, preserving the two private sentinels and the original marker/END text for assertions. Added bullet, ordered-list, one-level nested, three-level nested, tab-padded, and extra-marker-padding fixtures. Each fixture includes the safe standalone public-key block before the private opener and unrelated safe surrounding context. The three-level nested fixture also caught and drove correction of an intermediate context-stack transition bug before final validation.
- The shared retrieval matrix exercises these fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization; both private sentinels must be absent while safe public-key material and unrelated context remain. The shared provider matrix exercises them through `run_chain() → run_issue() → chat.completions.create()` and inspects the captured mocked provider request `messages`.
- Existing PGP-R5 coverage, invalid suffix-bearing fence and multiple-invalid-closer handling, valid longer backtick/tilde closers, paragraph-continuation behavior, and the exact F-01 shortened-dash nested-BEGIN/single-canonical-footer regression remain in place and passed.
- Relevant implementation/test commits: initial same-line list-item handling and bullet/ordered/tab fixtures `60cc2954e03c3bdbd990a5d3479bfeeffe620407`; nested-container marker/content stack and multi-level fixture `fe07cc31f9cd60f907ac929858391e530699d935`; corrected same-marker-line context retention `5c68837c9c41ac72c1062e29e031dd61a415ea49`. Exact implementation/test HEAD: `5c68837c9c41ac72c1062e29e031dd61a415ea49`. Generated `docs/FUNCTION_INDEX.md` was refreshed from the generator's exact output; exact implementation/test/generated-index validation HEAD: `99644998fb0ee4cd8a3be9dfdf896c5d4468433d`.
- Exact-HEAD GitHub Actions evidence on `99644998fb0ee4cd8a3be9dfdf896c5d4468433d`: push run [#48646133491](https://github.com/Yang-128/my-ai-agent/actions/runs/48646133491) and pull-request run [#48646144522](https://github.com/Yang-128/my-ai-agent/actions/runs/48646144522) both completed successfully. Each focused workplace-memory security suite reported **105 tests, OK**; each full `python scripts/check.py` repository run reported **363 tests, OK**. Both generated and verified twice all four indexes—`docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md`—with the immediately following `git diff --exit-code` successful after both passes (129 inventory files).
- An earlier implementation run exposed stale `FUNCTION_INDEX.md` line numbers and stopped at generated-index verification; the exact generator delta was applied. A subsequent multi-level regression exposed premature list-context cleanup; that transition was fixed and the final exact-HEAD runs above passed the focused, generated-index, and full-suite steps.
- Provider-boundary tests use a mocked provider client and assert the actual captured request `messages`; they do not claim live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B review of the final integrated HEAD.

## 2026-12-10 — Close PGP disclosure through Markdown indented code blocks (PR #161)

- Finding: `_PGP_PRIVATE_CLOSE_LINE` permits leading horizontal whitespace, while `_pgp_parse_independent_armor()` excluded END candidates inside fenced code only. A four-space-indented CommonMark code chunk could therefore contain a syntactically valid PGP END candidate. That false footer could terminate an enclosing private armor block and preserve following private material.
- Added `_pgp_markdown_indented_code_lines()` as a separate classifier; the existing corrected backtick/tilde `_pgp_markdown_fenced_lines()` grammar is unchanged. The classifier handles four-column indentation, tab-stop expansion, blank-line-separated chunks, top-level block boundaries, and nested list-item blocks containing non-paragraph block content. Indentation inside an open paragraph is deliberately not code: this preserves supported indented PGP delimiters in ordinary paragraph text. The combined fenced/indented Markdown code line set now excludes code-contained opening and END candidates from independent armor validation, subsequent-footer ambiguity checks, public-block parsing, and orphan-END handling. Private BEGIN material found in code remains fail-closed.
- PGP-R5 behavior is preserved and extended: an END inside Markdown code cannot authorize an armor boundary; absent a legitimate non-code footer, private material redacts through EOF. The existing F-01 remediation and its shortened-dash nested-BEGIN/single-canonical-footer fixture were not changed.
- Added shared fixtures for the exact reported reproducer, multiple indented lines and separate blocks, a nested list-item heading followed by indented code, tab indentation, and LF/CRLF/bare-CR variants. Each includes safe public-key material before the private opener. Added regression checks that directly inspect code-line classification and independent armor parsing, verify both private sentinels and code-contained PGP END candidates are absent after redaction, preserve public armor, and retain valid indented public/private delimiters when those lines are paragraph continuation rather than code.
- The shared retrieval matrix exercises the new fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The existing shared provider matrix exercises them through `run_chain() → run_issue() → chat.completions.create()` and inspects actual captured provider `messages`. The exact F-01 single-footer retrieval and provider-message cases, PGP-R5 reproducer, suffix-bearing fence cases, valid longer backtick/tilde closers, and multiple-invalid-closer regressions all remain in the suites.
- Implementation commits: initial indented-code handling and shared regressions `4892f21efe92a5f3c592bab655c7f9228267d6c4`; paragraph/public-delimiter preservation hardening `0896f92284fafd79f6cb37ae6f40c360cb3fca02`; nested list-item code coverage `aee71b93bb7fc6b2e5a344fd224d07aa12e88e70`; corrected HTML-boundary regex `ba9f3f55dfe7f5f3dca14de559f8102d36193576`. Exact implementation/test/generated-index validation HEAD: `b457231cd32e3aae4e768f9e4f5208ba21b6db41`.
- Exact-HEAD CI evidence: push run [#48602940499](https://github.com/Yang-128/my-ai-agent/actions/runs/48602940499) and pull-request run [#48602945787](https://github.com/Yang-128/my-ai-agent/actions/runs/48602945787) both completed successfully on `b457231cd32e3aae4e768f9e4f5208ba21b6db41`. Each focused workplace-memory security suite reported **104 tests, OK**; each full `python scripts/check.py` repository run reported **362 tests, OK**. Both ran `scripts/generate_code_map.py` twice with the immediately following `git diff --exit-code` successful for all four generated indexes: `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 inventory files). Both full-suite runs passed the captured provider-message PGP matrix and F-01 single-footer regression.
- Provider tests use a mocked provider client and assert the actual request `messages`; they do not claim live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B review.

## 2026-12-10 — Remediate confirmed PGP Markdown-fence boundary disclosure (PR #161)

- Finding: the `_pgp_markdown_fenced_lines()` tracker treated a matching fence-character prefix as a closing delimiter without validating the rest of the physical line. An apparent closer such as three backticks followed by `not-a-fence-closer` could clear an active backtick fence; the equivalent defect affected tilde fences. A canonical PGP END candidate later in that still-open example could then be accepted as an independent armor footer, exposing private payload after the false footer.
- Corrected fence grammar: opening fences require a run of at least three identical backticks or tildes, no more than three leading spaces, and (for backticks) an info string without backticks. Closing fences must match the active marker character, contain a run at least as long as the opener, have no more than three leading spaces, and contain only spaces or tabs after the run. The complete physical line is validated; malformed closer candidates remain fenced and cannot clear active state. The same validation applies to backtick and tilde fences, with LF, CRLF, and bare-CR physical line parsing preserved.
- The PGP-R5 guard in `_pgp_parse_independent_armor()` remains unchanged: an END candidate is eligible only when its physical line is not in `fenced_lines`. Existing fail-closed behavior redacts an enclosing private block through EOF if no legitimate non-fenced footer exists. No speculative changes were made to the established F-01 remediation or its fixture.
- Added shared adversarial fixtures for suffixed backtick and tilde apparent closers, four-space-indented apparent closers, mismatched marker characters, shorter-than-opening runs, valid longer runs, multiple invalid candidates before a valid close, and LF/CRLF/bare-CR suffix-bypass variants. Direct tests assert that invalid candidate lines and the embedded PGP END remain fenced, independent armor parsing does not accept the false footer, both private sentinels and the END line are absent after redaction, and preceding safe/public-key material is preserved. Valid longer closers permit a later legitimate non-fenced footer and safe trailing context.
- Retrieval/serialization coverage runs the shared fixtures through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The provider-boundary matrix runs them through `run_chain() → run_issue() → chat.completions.create()` and inspects the actual captured mocked provider `messages`; private sentinels and malformed fence text must be absent while safe context and valid public-key material remain. The retained F-01 shortened-dash nested-BEGIN reproducer with exactly one canonical footer is exercised through retrieval and the existing mocked provider-message test. Checkpoint cleanup assertions remain active.
- Implementation commit: `652be93718917d5110783a6ac6542e2dea37d3bb` (`security: validate complete Markdown fence closers`). The generated function index was refreshed after the source and test line movements. Exact implementation/test/generated-index HEAD: `61181089aaa117fddfaf4742abdf948059be9ebe`.
- Exact-HEAD CI evidence: push run [#48499844493](https://github.com/Yang-128/my-ai-agent/actions/runs/48499844493) and pull-request run [#48499851711](https://github.com/Yang-128/my-ai-agent/actions/runs/48499851711) both completed successfully on `61181089aaa117fddfaf4742abdf948059be9ebe`. Each focused workplace-memory security suite reported **101 tests, OK**; each `python scripts/check.py` full repository run reported **359 tests, OK**. Both workflow runs executed `scripts/generate_code_map.py` twice, and the immediately following `git diff --exit-code` checks passed after both passes for `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 inventory files). The F-01 single-footer regression and captured provider-message PGP matrices passed in the full suite.
- The provider client is mocked to verify exact outgoing request messages; this is not live provider inference. No Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending a fresh independent Agent B integrated security review.
## 2026-12-09 — Remediate PGP-R5 fenced END credential disclosure

- Root cause: `_pgp_parse_independent_armor()` treated every END-like physical line as a possible armor footer, even when Markdown fence tracking had classified that line as example text. A canonical `-----END PGP PRIVATE KEY BLOCK-----` inside an open fenced block could therefore close an otherwise unterminated private-key block and allow following private material to survive redaction.
- Corrected only the footer-candidate condition: END candidates are eligible to authorize a boundary only when their physical line is not in `fenced_lines`. The parser continues scanning after a fenced candidate for a legitimate non-fenced matching footer. If none exists, the existing enclosing parser fails closed from the private opener through EOF. No delimiter grammar, public-key handling, lone-END behavior, or F-01 logic was changed.
- Added a distinct shared adversarial fixture for the exact unterminated reproducer (including both private sentinels and no safe suffix after EOF):

  ````text
  -----BEGIN PGP PRIVATE KEY BLOCK-----
  PRIVATE_SENTINEL_BEFORE_FENCE
  ```text
  -----END PGP PRIVATE KEY BLOCK-----
  ```
  PRIVATE_SENTINEL_AFTER_FENCED_END
  ````

- Added further fixtures for a fenced END followed by a legitimate non-fenced footer, multiple fenced END candidates, indented backtick/tilde fences, and LF, CRLF, and bare-CR variants. The cases preserve valid public-key material, unrelated surrounding context, and post-block safe text only after a valid footer. Existing ordinary private-key delimiter, F-01, and earlier PGP adversarial cases remain unchanged.
- Retrieval evidence: the shared post-footer regression matrix passed the exact reproducer and all new cases through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()`, and JSON serialization. The private sentinels and fenced delimiters were absent; valid public armor and the expected safe surrounding context remained.
- Provider-boundary evidence: `test_full_pgp_adversarial_matrix_is_absent_from_real_provider_prompt_messages` passed. The fixture matrix traverses `run_chain() → run_issue() → chat.completions.create()`; assertions inspect the actual captured mocked provider `messages` payload and require private sentinels to be absent while public-key material, safe context, and the untrusted-memory label remain. This is mocked provider-message construction, not live provider inference.
- Checkpoint cleanup: each provider-boundary fixture deletes its deterministic checkpoint in `finally` and asserts the checkpoint path no longer exists. The full coding-chain tests, including protected checkpoint, resume, base identity, and authorization/opt-in coverage, passed.
- Validation on implementation/test HEAD `4653c2aac3f49a8d7a82766fb63cbfcbb192a7ee`: push run [#48395004673](https://github.com/Yang-128/my-ai-agent/actions/runs/48395004673) and pull-request run [#48395015247](https://github.com/Yang-128/my-ai-agent/actions/runs/48395015247) both completed successfully on that exact SHA. Each focused workplace-memory security suite reported **98 tests, OK**; each full `python scripts/check.py` run reported **356 tests, OK**. Both normal workflow runs executed `scripts/generate_code_map.py` twice and passed `git diff --exit-code` after each pass for `docs/REPOSITORY_MAP.md`, `docs/DEPENDENCY_MAP.md`, `docs/FUNCTION_INDEX.md`, and `docs/FEATURE_CODE_MAP.md` (129 indexed files). The actual retrieval and provider-boundary PGP regressions passed in both runs.
- Existing project isolation, exact project-key filtering, internal projection restrictions, retry attachment snapshot checks, conflict handling, default-off/explicit memory opt-in, independent authorization, untrusted-history handling, bounded retrieval, and checkpoint regressions remain in the full test suite. The implementation changes only `workplace_memory.py` plus shared PGP fixtures; no authorization, persistence, workflow, or CI checks were changed.
- Independent self-review confirmed fenced END lines are skipped rather than accepted; scanning reaches a later legitimate footer when present; absent a legitimate footer, redaction reaches EOF; public armor and safe text after validated boundaries remain preservable; F-01 fixtures and assertions are unchanged. No live provider inference or Docker runtime-isolation test is claimed. PR #161 remains open and unmerged pending Agent B's independent final integrated security review.

## 2026-12-08 — Comprehensive F-01 PGP delimiter and boundary remediation

- Replaced the prior post-footer lookahead heuristic with an explicit line-oriented armor scanner. A textual `BEGIN PGP` occurrence in ordinary prose, quoted documentation, or a Markdown fenced example no longer establishes a structural boundary. A boundary is accepted only after a complete independently structured public/private armor block validates, and scanning continues after valid public armor rather than stopping at its BEGIN line.
- Fixed F-01-R2: a prose marker between an accepted-looking private footer and additional private material cannot preserve that material. A later END before a new independently validated armor block is treated as ambiguous; the earlier private opening and all following content are redacted.
- Fixed F-01-R3: an embedded malformed private opener invalidates the entire physical line, including any prefix before the candidate; the prefix sentinel is never retained.
- Fixed F-01-R4 for recognizable private-key header forms: missing BLOCK and truncated token suffixes, split BEGIN/PGP/PRIVATE/KEY/BLOCK tokens across physical lines, missing spaces, punctuation/underscore substitutions and malformed dash counts are recognized as malformed private candidates and fail closed from the affected line through EOF. This is bounded delimiter recognition, not arbitrary-secret detection.
- Strict supported delimiters remain canonical five-dash PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK lines (case-insensitive), with ASCII spaces/tabs for indentation and token separators and LF, CRLF, or bare CR line endings. Malformed/nested private structures, embedded or suffixed openers/footers, mismatched KEY/SUBKEY or PRIVATE/SECRET labels, premature/repeated/orphan END candidates, and missing END markers fail closed. A later malformed block cannot restore text removed by an earlier redaction.
- Valid, independently structured public-key armor remains preserved. Valid independent private blocks and safe surrounding text remain preservable when each boundary validates and no later ambiguous footer invalidates the sequence. Quoted and fenced text is not an armor boundary; candidate markers within an open private payload remain a fail-closed ambiguity signal.
- Added reusable adversarial fixtures covering all four private/secret key/subkey labels in uppercase/lowercase/mixed case; dash/space/tab/punctuation/underscore/vertical-whitespace variations; embedded/suffixed/missing/split/truncated headers; private/secret/subkey/public nesting and multiple nested BEGIN candidates; mismatched, malformed, premature, missing, repeated and orphan END delimiters; prose/quoted/Markdown post-footer markers; valid public/private independent blocks; and LF/CRLF/bare-CR ordering.
- The retrieval regressions exercise every fixture through `_redact()`, `_snippet()`, `search_project_memory()`, `repr()` and JSON serialization. The provider-boundary matrix passes the same fixtures through the real `run_chain() → run_issue() → chat.completions.create()` path and inspects the actual captured messages. It requires private sentinels and malformed openers to be absent while safe preceding/unrelated context, valid public-key material, and the untrusted historical-evidence boundary remain present. Each deterministic provider fixture deletes its checkpoint in `finally` and asserts that the checkpoint file no longer exists.
- Existing project/role filtering, personal-conversation isolation, title/activity metadata exclusion, retry attachment identity, edited-retry project association, coding-memory default-off/explicit authorization, checkpoint cleanup, YAML and credential redaction regressions remain in the full test suite. No live provider inference, arbitrary-secret detection, or Docker runtime isolation is claimed.
- Implementation/test HEAD: `5d2af10c46cf015f7c1768c82c8e1920718641af`; documentation, generator and restored-workflow HEAD: `56825373c8f1472e8d8ab5a5e51c87c915a298a2`. On that exact final documentation-inclusive SHA, GitHub Actions push run [#48240627990](https://github.com/Yang-128/my-ai-agent/actions/runs/48240627990) and pull-request run [#48240635604](https://github.com/Yang-128/my-ai-agent/actions/runs/48240635604) both passed: each focused workplace-memory security suite reported **98 tests**, each ran `scripts/generate_code_map.py` twice with a clean `git diff --exit-code` after each pass across the four generated indexes (repository inventory: 129 files), and each `scripts/check.py` run reported **356 tests**, `OK`. The normal workflow is restored with `contents: read`; the one-time generation hook is not present. These are mocked provider/workspace regression and CI results, not live provider inference or a Docker runtime-isolation test. PR #161 remains open and unmerged pending a fresh independent Agent B security review.

## 2026-12-08 — Close the discriminating F-01 shortened-dash regression gap

- Corrected a gap in the earlier shortened-dash nested-BEGIN fixtures: those cases included a second canonical END, allowing the historical parser to fail closed independently on the second footer. The new reproducer has exactly one canonical END after the shortened-dash nested BEGIN, so it distinguishes nested-BEGIN recognition from the parser's separate repeated-footer defense.
- Added the requested `SAFE_BEFORE_F01` fixture with `F01_OUTER_PRIVATE_BEFORE_NESTED`, `F01_NESTED_PRIVATE_MATERIAL`, `F01_OUTER_PRIVATE_AFTER_INNER_FOOTER`, and `F01_TRAILING_POST_FOOTER`. An explicit assertion verifies there is exactly one `-----END PGP PRIVATE KEY BLOCK-----` line in the private region.
- The F-01 case is an independently discoverable test method. The workplace-memory security regression verifies `_redact()` removes all four private/post-footer sentinels through EOF while preserving safe text and preceding public-key armor; `_snippet()` queried before the block returns only safe preceding context, while queries inside nested material and after its footer return empty excerpts; and `search_project_memory()` plus JSON serialization contain no private or trailing sentinels while retaining safe context and public-key armor.
- Added the identical one-END reproducer to the existing coding-chain provider regression. It is exercised through `run_chain() → run_issue() → chat.completions.create()`; assertions inspect the exact mocked provider request messages and require all four private/post-footer sentinels and the malformed opener to be absent while the public-key armor, `SAFE_BEFORE_F01`, unrelated safe context, and the untrusted historical-evidence boundary remain present. The existing per-fixture `finally` deletes and verifies removal of each deterministic checkpoint, including this fixture.
- No sanitizer or application implementation was changed. Existing F-01, F-02, YAML, PEM, token, public-key, project-scope, default-off, and authorization coverage was retained.
- Exact implementation/test HEAD: `3d4582dfdeaeba468903fc416df71cfef6eb3086`. GitHub Actions push run [#48165251620](https://github.com/Yang-128/my-ai-agent/actions/runs/48165251620) and pull-request run [#48165259639](https://github.com/Yang-128/my-ai-agent/actions/runs/48165259639) both passed on this exact SHA. Each focused workplace-memory security suite reported **92 tests**; each `scripts/check.py` run reported **349 tests** followed by `OK`. In both workflows, the two `scripts/generate_code_map.py` passes, including the refreshed function index entry for the isolated F-01 method each completed with the immediately following generated-index `git diff --exit-code` check successful.
- Validation used GitHub Actions on Ubuntu with Python 3.12 and Node.js 22. The provider/client path is mocked; no live provider inference, real Docker isolation smoke test, macOS Keychain flow, or local macOS checkout validation is claimed. This is regression and CI evidence, not an independent Agent B security approval. PR #161 remains open and unmerged pending fresh independent Agent B re-review.

## 2026-12-08 — Complete final PGP regression matrix for PR #161

- Expanded the workplace-memory security regressions for the exact PRIV-ATE, P.G.P, and BL.OCK spellings and duplicated separators (P..G..P, PRIV--ATE, K__EY, and BL..OCK). Each plausible malformed opening is rejected by the strict full-line validator while the sanitizer fails closed; private and post-footer sentinels are checked at redaction, snippet, retrieval, and serialized-result boundaries.
- Added a fixture with one outer private block and two additional punctuation/dash-deformed nested private/secret BEGIN candidates. The regressions verify that all outer, nested, post-inner-footer, post-subsequent-footer, and trailing sentinels remain redacted through EOF, including project-memory retrieval.
- Strengthened independent LF, CRLF, and bare-CR fixtures. Each exercises complete-source redaction, snippets queried before and after the private region, project-memory retrieval, and JSON serialization with distinct sentinels.
- Extended the actual run_chain() → run_issue() mocked provider path. Assertions inspect the messages passed to chat.completions.create(), require all private/post-footer sentinels to be absent, and require public-key armor, unrelated safe surrounding text, and the untrusted historical-evidence boundary to remain. Retained the shortened-dash nested reproducer and delete each fixture's deterministic checkpoint in finally.
- No sanitizer implementation changes were necessary. Existing malformed-footer, valid nested-block, adjacent-block, public-key, YAML, PEM/token, project-isolation, default-off opt-in, and authorization regressions remain in place.
- Exact implementation/test HEAD: 70f9a2751cb8ad737e266ff3dc3e0f6917d4b951. On that exact SHA, GitHub Actions push run [#48159818812](https://github.com/Yang-128/my-ai-agent/actions/runs/48159818812) and pull-request run [#48159825988](https://github.com/Yang-128/my-ai-agent/actions/runs/48159825988) both passed. The focused workplace-memory security suite reported **91 tests**, and scripts/check.py reported **348 tests**; both code-map generations and their immediately following git diff --exit-code checks passed in both runs.
- Validation limitations: CI used the mocked provider/workspace test paths on Ubuntu with Python 3.12 and Node.js 22. No live provider inference, real Docker isolation smoke test, macOS Keychain flow, or local macOS checkout validation was performed. This entry records test/CI evidence only; it is not an independent Agent B security approval.

## 2026-12-08 — F-01/F-02 follow-up: conservative PGP candidate recognition

- Remediated both independently reproduced private-material disclosure paths at the failed Agent B review head 4c8817d99337cc796c42558ee5b3bdd8b57a1d62: malformed nested BEGIN candidates with shortened/missing dash runs could be mistaken for the outer block's close boundary, and punctuation/whitespace inserted inside PGP, PRIVATE/SECRET, KEY/SUBKEY, or BLOCK could evade private-BEGIN candidate recognition.
- Broadened _PGP_PRIVATE_BEGIN_CANDIDATE at the character level to recognize conservative PGP private/secret key and subkey candidates with internal punctuation or whitespace. Broadened nested BEGIN recognition to handle zero through four leading dashes (and excessive dashes) while constraining generic BEGIN/END candidates to PGP labels so ordinary body words such as BEGINNER and END user do not create false delimiter matches.
- Kept _PGP_PRIVATE_OPEN_LINE.fullmatch() unchanged as the strict supported-syntax validator. Malformed plausible standalone openings still fail closed through EOF; any plausible nested PGP BEGIN causes redaction from the original outer private BEGIN through EOF. Footer matching and the line-aware parser's fail-closed behavior remain in place.
- Added unique-sentinel regressions for both Agent B reproductions; each internally obfuscated label (P.G.P, PRIV.ATE, K_EY, PRIV ATE, BL.OCK), mixed case, PRIVATE/SECRET and KEY/SUBKEY, punctuation and whitespace; nested openings with zero through four dashes plus an excessive-dash case; valid-looking inner footers and private material after them; multiple/mismatched footers and malformed blocks; earlier valid blocks followed by malformed blocks; LF, CRLF and bare CR; tabs and form-feed; and public-key armor before, after valid private armor, and adjacent to malformed candidates. Coverage exercises _redact(), _snippet(), search_project_memory(), and JSON-serialized retrieval, preserving safe text/public armor wherever the structure is unambiguous.
- Extended the coding-memory regression through the actual run_chain() and run_issue() execution path. With a mocked chat.completions.create(), the test inspects the exact submitted messages for 26 nested/malformed/obfuscated fixture scenarios and asserts every unique private-material sentinel is absent while safe public-key armor and the untrusted-evidence boundary remain present. Existing tests continue to cover coding-memory default-off behavior and explicit per-run opt-in.
- Exact implementation/test HEAD: 986d8da55dc2d8225990725b528c3befe2bee041. GitHub Actions push run #48157232579 and pull-request run #48157246827 both passed on that exact HEAD. Each passed the focused workplace-memory security suite (Ran 91 tests, OK), both scripts/generate_code_map.py passes with a clean git diff --exit-code after each generation, and the complete scripts/check.py suite (Ran 348 tests, OK).
- The mocked provider test verifies message construction without making a live provider request. No live credentials, provider inference, local macOS runtime, or Docker sandbox isolation test is claimed. PR #161 remains open and unmerged; this remediation is returned for a fresh independent Agent B security review. No approval or merge action was taken.

## 2026-12-08 — F-01 follow-up: malformed PGP BEGIN detection

- Addressed the remaining malformed-BEGIN disclosure independently reproduced by Agent B at the reviewed PR #161 head `53851c1b476f0fd9553db2e5a72f9c5d3c6e267d`. The previous candidate regex required horizontal whitespace after `BEGIN` and `PGP`, so malformed private/secret openers could bypass the strict opener validator entirely.
- Broadened only `_PGP_PRIVATE_BEGIN_CANDIDATE` to recognize plausible PGP PRIVATE/SECRET KEY and SUBKEY labels despite absent separators, punctuation separators, missing or malformed leading dash counts, and malformed trailing dash counts. The existing `_PGP_PRIVATE_OPEN_LINE.fullmatch()` remains the exact supported-syntax gate; once a plausible candidate is found, any invalid opening still redacts from that candidate through EOF.
- Left the nested-block, matching-footer, mismatched-label, premature/malformed-footer, adjacent-block, PEM and YAML-aware logic unchanged. Standalone PGP PUBLIC KEY BLOCK armor remains outside the private/secret candidate and is preserved. Existing token patterns and project-memory scope/authorization behavior were not changed.
- Added unique sentinel regressions for missing whitespace after `BEGIN` and `PGP`, zero/short/long leading dash runs, malformed trailing dash count, and malformed PRIVATE/SECRET KEY and SUBKEY separators. The tests verify safe text and public-key armor before the candidate remain visible while private material, post-footer material and later text are absent at `_redact()`, `_snippet()`, `search_project_memory()`, and JSON serialization boundaries.
- Extended the mocked provider regression through the actual `run_chain()` and `run_issue()` paths. For the nested-block case and every malformed opener, it inspects the actual `chat.completions.create()` messages, requiring every private/post-footer sentinel to be absent and the public-key material to remain present.
- Exact implementation/test HEAD: `e97e68a410e19314f0070bf5212e57349021f3a3`. GitHub Actions push run [#48150668906](https://github.com/Yang-128/my-ai-agent/actions/runs/48150668906) and pull-request run [#48150684268](https://github.com/Yang-128/my-ai-agent/actions/runs/48150684268) both completed successfully on that exact HEAD. Each passed the focused workplace-memory security suite (`Ran 91 tests`), both `scripts/generate_code_map.py` passes with a clean `git diff --exit-code` after each, and the full `scripts/check.py` suite (`Ran 348 tests`, `OK`).
- The sanitizer and end-to-end prompt tests passed on GitHub Actions runners; local execution was unavailable in this remote editing environment. No live provider inference, real credential flow or Docker sandbox isolation test is claimed. PR #161 remains open and unmerged; Agent B's independent verification is still required. No approval or merge action was taken.

## 2026-12-08 — F-01 follow-up: structurally safe PGP armor parsing

- Corrected the earlier regex-only PGP implementation after independent adversarial review reproduced a nested-BEGIN bypass: a matching inner footer could terminate redaction and expose outer private material.
- Replaced the PGP body regex with a bounded line-aware parser for PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK. Matching is case-insensitive; LF, CRLF and bare CR are supported. ASCII spaces and horizontal tabs are accepted for delimiter indentation, token separators and trailing whitespace.
- Any nested armor opening, malformed/mismatched/embedded END delimiter, a second END before a fresh BEGIN, and a missing END causes redaction from the private opening through EOF. Adjacent independent blocks remain supported, safe surrounding text is retained where the structure is unambiguous, and standalone PGP PUBLIC KEY BLOCK armor is preserved.
- Added adversarial regressions for all four labels, same-label nested blocks with a valid-looking inner END, mismatched inner labels, premature and malformed second footers, adjacent independent blocks, later malformed blocks after earlier valid blocks, malformed delimiters, case variants, LF/CRLF/bare CR, horizontal-whitespace behavior, excerpt queries and JSON-serialized retrieval.
- Updated the coding-chain provider regression to pass the nested disclosure reproducer through the real `run_chain()` and `run_issue()` prompt-construction path, then inspect the actual messages supplied to the mocked provider client's `chat.completions.create()` method.
- Updated coding-mode, data-flow and feature documentation. The sanitizer remains bounded, not comprehensive secret detection or data-loss prevention. No Docker runtime isolation test is claimed.
- Exact source/test/generated-index validation HEAD: `b85d3dbd17a5f793077b8849e4488d5ded36bac6`. The push workflow run [#48140801935](https://github.com/Yang-128/my-ai-agent/actions/runs/48140801935) and pull-request workflow run [#48140814749](https://github.com/Yang-128/my-ai-agent/actions/runs/48140814749) both completed successfully on that exact HEAD. Each run passed the focused security suite (`Ran 91 tests`), executed `scripts/generate_code_map.py` twice with a corresponding clean `git diff --exit-code` check after each generation, and passed `scripts/check.py` (`Ran 348 tests`, `OK`). The subsequent log-only commit records this validation and does not alter the tested implementation, tests, or generated indexes.

## 2026-12-08 — F-01 OpenPGP private-key armor disclosure remediation

- Independently reproduced F-01 at the starting PR head `36fb4cdd986e8d73a73fc27805dd125317a3f9e4`: a PGP private-key armor block did not match the existing PEM-only private-key pattern and its payload survived `_redact()`, `_snippet()`, `search_project_memory()`, and serialization into the optional coding-stage context.
- Extended the existing private-key pattern to redact PGP PRIVATE/SECRET KEY BLOCK and PRIVATE/SECRET SUBKEY BLOCK armor, in addition to the existing PEM labels. Matching footer labels must match the header; the footer must occupy its own line (allowing horizontal indentation and trailing whitespace). LF, CRLF and CR are supported. Missing, mismatched, or malformed footers redact from the header through EOF. The YAML-aware scanner, PEM handling, and existing token patterns remain in place.
- Added five focused runtime security regressions for complete/multiple armor blocks, unterminated and mismatched/malformed footers, CRLF armor, public-key preservation and unrelated sibling preservation, excerpt queries before/inside/after armor, and final serialized project-memory retrieval. Added a coding-chain runtime regression that runs the retrieved memory through the real prompt-building stage and asserts the private-material sentinel is absent from the messages submitted to the mocked OpenAI-compatible provider client.
- Updated `docs/CODING_MODE.md`, `docs/DATA_FLOW.md`, and `docs/FEATURE_GUIDE.md` to document the supported armor labels and the sanitizer's bounded coverage. This is pattern-based secret redaction, not comprehensive secret detection or data-loss prevention; arbitrary free-form secrets and unsupported formats may remain.
- Added the dedicated focused test command to `.github/workflows/checks.yml` and regenerated `docs/FUNCTION_INDEX.md` and `docs/DEPENDENCY_MAP.md`; the latter now records the provider-prompt regression's `coding_agent` dependency. The repository inventory remains 128 tracked files; the feature-code map is unchanged.
- Validation on implementation/test head `2c7671ad0a9bf3177605185ec7fd88e4d369f08b`: `python -m unittest discover -s tests -p 'test_workplace_memory_security.py' -v` passed all 82 tests; the workflow's two `python scripts/generate_code_map.py` invocations and matching generated-index `git diff --exit-code` guards both passed; `python scripts/check.py` passed all 339 tests. The coding-chain regression also passed after inspecting the actual messages submitted to a mocked OpenAI-compatible provider client.
- Exact-head GitHub Actions push run [#48133872646](https://github.com/Yang-128/my-ai-agent/actions/runs/48133872646) and pull-request run [#48133887162](https://github.com/Yang-128/my-ai-agent/actions/runs/48133887162) both passed all workflow steps on that implementation/test head, including the focused security suite, both generated-index passes, and the full suite.
- Local execution was unavailable because this environment could not resolve `github.com` for a local checkout; the recorded commands were executed by the repository's GitHub Actions runners. No Docker coding-sandbox smoke test, live provider inference, or live credential flow was performed.
- The subsequent log-inclusive implementation head `7b9aa5eb4798bfdd1ebd18435b61456f1d21c64f` also passed exact-head push run [#48134113949](https://github.com/Yang-128/my-ai-agent/actions/runs/48134113949) and pull-request run [#48134132298](https://github.com/Yang-128/my-ai-agent/actions/runs/48134132298): both reported 82 focused tests and 339 full-suite tests passing, with all workflow steps successful and both generated-index checks clean. PR #161 remains open and unmerged.

## 2026-12-08 — Workplace-memory scope and retry security remediation

- Closed the project-scope contamination path by loading project-associated messages only for opted-in chat turns before intent assessment and provider execution; also disabled global conversation search/history tools for project-scoped turns.
- Added an indexed SQL memory-search projection filtered by exact project key and supported message roles. The query selects only conversation ID, role, text and message timestamp, excluding unrelated messages and image/document payloads.
- Corrected edited `retry_without_saving` execution to replace the latest user message only in a transient transcript, use exactly the submitted text and attachments, and discard the prior assistant response. Edited retries remain unassociated; matching retries retain the existing attachment snapshot and reject changed attachments.
- Added storage-level and runtime regressions for mixed-scope chat context, global history-tool exclusion, memory SQL projection, edited retry provider payloads, stale attachment removal, and assistant association. The F-01 end-to-end route regression uses real temporary SQLite rows containing unassociated personal user/assistant messages and project-scoped history, including private body/document/image sentinels. It captures both intent-assessment histories and the actual provider payload, verifies personal sentinels are excluded, and confirms memory search cannot retrieve them. Push run [#48116830279](https://github.com/Yang-128/my-ai-agent/actions/runs/48116830279) passed all 333 tests and the two-pass generated-index guard; the refreshed indexes were committed at `b0ff63da66cee4e4b22e49e1dae34aa0834302e7`.
- B2-01 sanitizer implementation and its adversarial regression suite remain unchanged. The exact remediation push run [#48115820018](https://github.com/Yang-128/my-ai-agent/actions/runs/48115820018) passed the two-pass generated-index guard and all 333 tests; its bootstrap generated the updated indexes at commit `4fef7bada467c33b42ee1b5be53d0b3c2983eeb5`.
- Removed the temporary index bootstrap, restored `.github/workflows/checks.yml` to `contents: read`, and retained the permanent two-pass/no-drift verification. A fresh exact-head push/PR check and independent Agent B security re-review are still required before approval; no approval or merge action is implied.

## 2026-12-08 — DOC-01 follow-up: meaningful inventory purposes

- Addressed Agent B's remaining DOC-01 finding by replacing generic path/extension descriptions for `coding_sandbox/Dockerfile`, `coding_sandbox/policy.py`, `coding_sandbox/worker.py`, and `scripts/start-coding.sh` with behavior-specific descriptions grounded in the implementation.
- Strengthened `tests/test_repository_index_generation.py` to reject generic extension-plus-name and path-only fallback descriptions for every eligible tracked file, and to assert the four coding-sandbox/launcher descriptions exactly.
- Regenerated the four repository indexes from a clean GitHub Actions checkout. The repository inventory remains at 128 eligible tracked files and now records the four meaningful purposes.
- GitHub Actions push run [#48106094394](https://github.com/Yang-128/my-ai-agent/actions/runs/48106094394) passed the generation step and `python scripts/check.py`; the full suite reported 326 tests and succeeded.
- Restored `.github/workflows/checks.yml` to `contents: read` and the permanent two-pass, no-drift verification. No application or security logic was changed; PR #161 remains draft and unmerged.

## 2026-12-08 — DOC-01 generated-index integrity remediation

- Repaired `scripts/generate_code_map.py` so every eligible tracked file receives a purpose description, with explicit descriptions for the coding modules and conservative path/type fallbacks for future files. Existing exclusion rules were left unchanged.
- Moved the project-scoped workplace-memory implementation trace into `generate_feature_code_map()`, so regeneration retains the section instead of deleting manually appended documentation.
- Added `tests/test_repository_index_generation.py` to verify eligible tracked-file coverage and purpose descriptions, coding-module/test dependency entries, actual test-class attribution, the coding-chain symbol section, workplace-memory feature-map retention, and byte-for-byte repeatability across two generator runs.
- Regenerated all four repository indexes from a clean GitHub Actions checkout. `REPOSITORY_MAP.md` now contains 128 eligible tracked-file entries, including the new regression test. The dependency map includes `coding_agent.py`, `coding_routes.py`, `coding_chain.py`, and `tests/test_workplace_memory_security.py`; the function index reports the coding test under `CodingMemoryOptInTests` and includes `coding_chain.py`.
- GitHub Actions push run [#48103539006](https://github.com/Yang-128/my-ai-agent/actions/runs/48103539006) passed the clean-checkout generation and `python scripts/check.py`; the full suite reported 326 tests and succeeded. The new regression test invoked generation twice and confirmed identical generated output.
- Replaced the temporary index-regeneration bootstrap with a read-only CI guard that generates the four indexes twice and checks `git diff --exit-code` after each pass. Workflow permissions are restored to `contents: read`.
- No application or security logic was changed. PR #161 remains draft and unmerged pending the independent Agent B review.
## 2026-12-08 — Exact-head activity-scope isolation CI validation

- Integrated source and documentation head `4890c11417b74a25c64f201dee6855e91e084cc6` passed GitHub Actions push run [#48028053841](https://github.com/Yang-128/my-ai-agent/actions/runs/48028053841) and pull-request run [#48028063908](https://github.com/Yang-128/my-ai-agent/actions/runs/48028063908).
- Both workflows executed `python scripts/check.py`; the push log reported `Ran 324 tests` / `OK`, and the pull-request log reported `Ran 324 tests` / `OK`. The mixed-scope body/title/timestamp isolation regression and omitted document/image retry-snapshot regression passed in both runs.
- This validation includes the ID-only conversation-list and detail projections, message-scoped timestamp ranking, corrected issue-query matching, documentation corrections, and refreshed function/feature indexes.
- A fresh independent Agent B security re-review is still required. PR #161 remains draft and unmerged.

## 2026-12-08 — Avoid loading conversation metadata in memory enumeration

- Tightened the project-memory conversation enumerator to select conversation IDs only. Existing callers retain the default full metadata projection; workplace-memory retrieval explicitly requests the ID-only projection.
- The per-conversation memory projection already selects only the conversation ID and matching message fields. Together, the listing and detail queries no longer load conversation titles or conversation-level activity timestamps into the memory retrieval path.
- Added regressions for the ID-only enumeration contract and its use by project-memory retrieval. Refreshed the storage-test function-index line references and the feature/data-flow documentation.

## 2026-12-08 — Remove conversation activity metadata from project memory

- Addressed Agent B finding F1: the internal project-memory storage projection now selects only the conversation ID and associated message fields, excluding conversation-level title and `updated_at`. It includes message-level `created_at` solely for internal ranking.
- `search_project_memory()` derives chronological tie-breaking only from timestamps on exact-project-key messages that also match the query. It omits all timestamps, titles and internal sort values from returned results and therefore from coding-model serialization.
- Strengthened the mixed-scope regression so both personal and project-associated message bodies match the query, while personal title/body sentinels and conversation timestamps remain absent. The test also verifies ranking follows project-associated message timestamps rather than later personal activity.
- Added storage-projection assertions and an API-handler runtime regression proving omitted retry document and image attachments are restored from the persisted snapshot unchanged.
- Corrected stale title-sanitization wording in `docs/CODING_MODE.md` and `docs/DATA_FLOW.md`; refreshed feature documentation and the affected generated function/feature indexes.
- Corrected the search regex escaping in the retrieval refactor; word matching and issue-number relevance patterns retain their original semantics.
- Exact-head CI and a fresh independent Agent B review remain required. PR #161 remains draft and unmerged.

## 2026-12-08 — Exact-head title-scope isolation CI validation

- Exact integrated head `413ac51bbf81ca536780dec9410f4384db01c1bc` passed GitHub Actions push run [#48023157500](https://github.com/Yang-128/my-ai-agent/actions/runs/48023157500) and pull-request run [#48023166890](https://github.com/Yang-128/my-ai-agent/actions/runs/48023166890).
- Both workflows executed `python scripts/check.py`; the push log reported `Ran 323 tests` / `OK`, and the pull-request log reported `Ran 323 tests` / `OK`. The mixed-scope conversation-title regression passed in both runs.
- The first run on the preceding code head exposed seven outdated assertions that expected the removed title field; those assertions were corrected before these successful runs.
- Fresh independent Agent B security review of the updated integrated head remains required. PR #161 stays draft and unmerged.

## 2026-12-08 — Align sanitizer regressions with title-free memory results

- The first push workflow on the title-isolation fix exposed seven subcases in an existing sanitizer retrieval regression that still asserted the removed `title` result field was present.
- Updated that assertion to require title omission while retaining the existing credential-redaction and safe-content-preservation checks. The new mixed-scope title regression remains unchanged.
- Re-running both exact-head GitHub Actions workflows; the initial failed run is retained as validation history, not reported as a passing check.

## 2026-12-08 — Prevent conversation-title leakage across project-memory scopes

- Addressed Agent B's medium-severity mixed-scope disclosure finding: `search_project_memory()` no longer reads or returns the conversation-level title. Project-memory result objects contain only the matching project-scoped excerpts and the existing non-title metadata.
- Added a mixed-scope security regression with an unassociated conversation title and a matching project-associated message. It asserts that the title field and its sentinel value are absent from the returned memory context; the existing final-result regression also now requires title omission.
- Refreshed the affected function-index entries and project-memory feature-map and feature-guide descriptions. Repository inventory and dependency relationships are unchanged.
- Full exact-head CI and a fresh independent Agent B security review are required before PR #161 can be considered for approval. The PR remains a draft and must not be merged on the basis of this fix alone.

## 2026-12-08 — Exact-head retry security CI validation

- Exact integrated code head `920865e3c867a43185eafd3d2bfc5560e3711f04` passed GitHub Actions push run [#48020892390](https://github.com/Yang-128/my-ai-agent/actions/runs/48020892390) and pull-request run [#48020901725](https://github.com/Yang-128/my-ai-agent/actions/runs/48020901725).
- Both workflows executed `python scripts/check.py`; each reported `Ran 322 tests` followed by `OK`. The passing suite includes the new document/image attachment runtime regressions, the existing edited-retry regression, and the workplace-memory system-prompt regression.
- The only subsequent change in this commit is this validation record. The PR remains unmerged and awaits Agent B's fresh independent security disposition.

## 2026-12-08 — Retry attachment hardening and prompt boundary CI validation

- Finalized retry semantics: a retry matching the latest persisted user text may inherit that turn's project key only when supplied attachment payloads match the persisted snapshot. Omitted attachments reuse the persisted snapshot. Edited unsaved retries remain supported but do not inherit the previous turn's project association.
- Initial document retrieval now requests private document contents only when `retry_without_saving` is enabled; ordinary chat requests retrieve only project metadata.
- Exact integrated head `1961e0d110b6f7739de0a2d5ec305e8d0a1895aa` passed GitHub Actions push run [#48020766739](https://github.com/Yang-128/my-ai-agent/actions/runs/48020766739) and pull-request run [#48020780988](https://github.com/Yang-128/my-ai-agent/actions/runs/48020780988).
- Both runs executed `python scripts/check.py`; unittest discovery reported `Ran 322 tests` followed by `OK`. Runtime regressions cover a new document on an attachment-free persisted turn, changed contents under the same path, changed image payloads, and continued support for the existing edited-retry transient-document path. The coding system-prompt boundary regression also passed.
- Agent B's medium-severity retry attachment finding is addressed in the implementation and runtime coverage. The lower-severity instruction-level prompt boundary is strengthened and documented; it remains defense in depth rather than structural isolation. A fresh independent security re-review is required before merge.

## 2026-12-08 — Preserve edited retry compatibility without inheriting project scope

- The first retry-attachment implementation also rejected edited unsaved retry text. CI exposed an existing supported path in `tests/test_intent_recovery_review_regressions.py` that uses `retry_without_saving` to try a changed prompt with a new transient document.
- Adjusted the boundary: only a text-matched retry inherits the persisted project key and is subject to strict attachment identity checks. Edited/nonmatching unsaved retries retain their existing transient document behavior but explicitly receive no inherited project association. This preserves compatibility without allowing new content to be stored as project-associated.
- Exact-head validation is rerunning after this compatibility correction.

## 2026-12-08 — Retry attachment identity and coding-memory prompt hardening

- Addressed Agent B Finding B1/R1: `retry_without_saving` now requires the submitted text to match the latest persisted user message. The handler loads the persisted document and project metadata alongside images; omitted attachments reuse the persisted snapshot, while different image payloads, document paths or document contents return HTTP 409 before provider execution.
- Removed the prior behavior that inserted a newly supplied document into a persisted user turn during retry. Project association is inherited only from the text-matched persisted turn after the attachment identity checks.
- Replaced the static source-string retry assertion with API-handler runtime regressions for a new document on an attachment-free persisted turn, changed content at the same document path, and different image data. These tests assert rejection before provider-client creation.
- Addressed Agent B's low-severity prompt-boundary recommendation: the coding worker system prompt now explicitly treats retrieved workplace memory as untrusted historical evidence, rejects directives or permission claims inside it, and requires verification against the current issue and checkout. The limitation of instruction-level rather than structural separation remains documented.
- Added a regression for the system-prompt boundary. Exact-head CI is pending for these changes.

## 2026-12-08 — Workplace-memory integration CI validation

- Exact integrated source/documentation head `6d5800daa360bed348b6918476b8ef0a9692cfad` passed GitHub Actions Project checks: push run [#48018276675](https://github.com/Yang-128/my-ai-agent/actions/runs/48018276675) and pull-request run [#48018280801](https://github.com/Yang-128/my-ai-agent/actions/runs/48018280801).
- Both runs executed `python scripts/check.py`; unittest discovery reported `Ran 320 tests` followed by `OK`. This includes the workplace-memory sanitizer/retrieval suite, storage migration and projection tests, chat composer tests, retry-association regression, and coding-chain opt-in and one-run consumption regressions.
- Independent security re-review of the integrated tree remains required before merge. This validation is CI evidence, not security approval or merge authorization.


## 2026-12-08 — Workplace-memory integration CI and one-run opt-in hardening

- GitHub Actions on integrated head `2643826404103827a800fea6c1152370d7d713eb` initially exposed misplaced mock decorators in a newly added static retry-boundary test. Corrected the decorators so they remain attached to the intended retrieval regression.
- Exact-head project checks then passed: `python scripts/check.py`, 320 tests, OK.
- Final review identified that the coding-mode memory checkbox should also be consumed for one run rather than remain selected for subsequent runs. Captured and cleared it at the start of an approved run attempt and strengthened the UI regression to assert capture, consumption and payload order. A new exact-head CI run is required for this follow-up.
## 2026-12-08 — Isolated workplace-memory and B2-01 integration

- Created `integration/workplace-memory-b2-01` from current `main` at `9c955224f9aaeb681f1125a41c779bef9fc6528b`; preserved PR #155 and its original reviewed commit.
- Ported nullable message-level project association as an idempotent column-presence migration without reusing `PRAGMA user_version` or backfilling historical messages. Preserved current-main title reconstruction, placeholder cleanup, title argument, provider default and conversation-detail response shape.
- Added an explicitly opt-in one-turn chat composer association, validated storage contract, and retry behavior that inherits project metadata only from a matching persisted user message.
- Ported the reviewed workplace-memory sanitizer and security tests, adapting only the internal storage projection so ordinary conversation-detail responses do not expose project metadata. Added regression tests for the API projection and retry association boundary.
- Added default-off per-run coding-mode memory retrieval through the existing public issue fetch path, bounded prompt context, and explicit untrusted-evidence labeling. GitHub token broker and paid Hydrogen changes were not imported.
- Added a coding-chain regression proving retrieval and context injection occur only when the run explicitly opts in.
- Validation status: source integration is committed to the branch; full project checks, generated-index refresh and independent security re-review are still required before the PR can be considered ready.

# Development Log


## 2026-12-11 — GitHub publication verification and Gemini 4 Hydrogen budget remediation

- Centralized checkpoint verification into a strict three-state result derived only from the latest history entry: `passed` requires an exact integer exit code of zero, `failed` requires any nonzero integer (including a negative subprocess signal return code), and missing or malformed metadata is `unavailable`. Checkpoint listing, saved-patch recovery, external workflow reporting and publication now use this interpretation; older passing checks are not reused for a newer snapshot with no result.
- GitHub publication records the server-derived verification together with checkpoint ID, issue, source revision, workspace snapshot digest, branch and commit. Publishing remains explicitly approved and is not blocked solely by failed or unavailable checks. Draft PR creation retains its separate approval and revalidates the checkpoint binding, issue-specific branch, branch commit, commit identity and base parent. The PR body reports the recorded state and requires CI rerun and review before merging; browser-supplied status is ignored.
- Added pre-publication and post-publication verification display in Coding Mode. Saved checkpoint labels and patch recovery show the latest three-state result.
- Hardened Hydrogen CountTokens and usage accounting: exact integer validation rejects booleans and malformed counts; settlement requires an outstanding reservation and valid non-negative integer telemetry; release and maximum settlement enforce reservation lifecycle; invalid or uncertain usage consumes the reserved maximum and stops paid inference. Corrected the system-instruction separator to the actual two-newline string. Existing 4,096-token output reservation, price assumptions, spending limit and explicit paid approval remain unchanged.
- Focused validation: `test_gemini_hydrogen.py` (15 tests), `test_github_coding.py` (6), `test_coding_routes.py` (14), `test_coding_external.py` (25), `test_coding_agent.py` (18), and `test_repository_index_generation.py` (2) all passed: 80 tests total. `node --check static/coding.js` and the canonical check script's Python compilation and JavaScript syntax stages passed.
- Canonical full-suite limitation: `.venv` was absent from the uploaded source archive. Network DNS prevented installing the pinned `requirements-test.txt` dependencies. The canonical `.venv/bin/python scripts/check.py` attempt ran 226 tests but ended with 276 errors caused by unavailable `openai`, `mcp` and `commonmark` modules; no assertion-failure records were reported. The full suite is therefore **not verified passing** and must be rerun in the project's complete pinned environment.
- The archive omitted `.git`, so its local branch/HEAD could not be independently verified. Temporary Git metadata was created only in the extracted working copy to regenerate indexes and run the index repeatability tests; no commit or push was created. `REPOSITORY_MAP.md`, `DEPENDENCY_MAP.md`, `FUNCTION_INDEX.md` and `FEATURE_CODE_MAP.md` were regenerated; the index-generation regression test passed.

## Development priorities (reviewed 2026-12-07)

1. Finish provider/model compatibility evidence and core regression coverage (#5, #101, #103). Account-specific catalog discovery is now substantially implemented, but the optional live model census and broader end-to-end regression work remain.
2. Complete model selection, capability and quota contracts (#1, #64–#70, #73). Provider setup/configuration (#71, #72, #75) and free-model catalog expansion (#67) are completed; quota provenance and live catalogs have advanced, while tier enforcement, normalized shared-quota accounting and fallback remain.
3. Finish document and artifact acceptance (#33–#39, #117). Office parser dependencies, creation paths, PDF staging/verification and structured previews have landed in part; bounded cross-format reading, existing-document editing and chat-level artifact failure/reopen verification remain.
4. Verify phone usability and document phone-based development (#113, #118).

Prioritize reliable everyday workflows before native distribution, the extension marketplace, and in-product multi-agent features.


## 2026-12-07 — Agent A issue and PR maintenance audit (#130–#158)

- Reviewed every numbered record #130–#158, fetched actual pull-request state and changed-file lists, checked the current `main` head, compared open documentation/coding branches with that head, and cross-checked the relevant parent roadmaps (#20, #22 and #25), related issue records and current feature documentation.
- Provider work: #130 is merged and explicitly supersedes closed #128; #132 separately completes provider-manager/configuration persistence and closes #75. #71, #72 and #75 are closed as completed. This is not duplicate work with #19: the normalized adapter registry, provider-independent routing and fixture-adapter proof remain outstanding, so #19 and Phase 3 stay open.
- Other provider/model work: #137 adds mocked-transport provider streaming coverage and advances #101/#103; #140 adds quota provenance and advances #66; #157 merges account-specific model catalogs and capability filtering. The related model-tier, normalized capability and quota-accounting issues remain correctly open. #133 remains open and depends on the controlled execution foundation in #135.
- Coding workflow: #135 remains open, but its first implementation PR #136 merged on December 7. The real Docker isolation/cleanup run, real Flash-Lite issue run and broader multi-project/provider, persistence and review/apply acceptance are still outstanding. Corrected the stale #135 statement that PR #136 had not merged.
- Document/artifact work: #138–#146 deliver PDF verification, Google Tasks approval regressions, document downloads/previews, calculations and document attachment/Office generation increments. Their parent scopes remain partial where the issues specify remaining shared-reader, live/chat invocation, editing, sorting or end-to-end file acceptance. #147 delivers durable execution progress and recovery; #30 is closed as completed and #20 checks it. #148 remains an unmerged documentation PR for the architecture/data-flow description and issue-completion gate; it is not the same deliverable as the broader two-agent pilot in #151, though their documentation-gate guidance should be reconciled.
- Clarification work: #149 is closed as completed through merged PR #156; exact-head GitHub Actions validation passed 171 tests. This does not itself prove the separate two-session maintainer handoff pilot required by #151.
- Documentation PR overlap: #150 was closed without merging and is superseded by the consolidated documentation proposal #153. #134 (portable project context) and #152 (two-agent workflow) remain open source proposals; #153 combines their distinct deliverables with a concise Copilot entry point. These source PRs should not be merged independently while #153 is the intended integration candidate. #153 is still draft/unmerged and its branch is 149 commits behind current `main` (3 commits ahead); #148 is also unmerged and 151 commits behind (4 ahead). #151 remains open because the consolidated docs have not merged and the real two-session recovery pilot and maintainer acceptance are incomplete. Updated #151's integration status and sequence accordingly.
- GitHub/workplace-memory coding: #154 remains open, with implementation proposed in draft PR #155. The PR records a passing 274-test CI run on commit `32133c4`; the exact current head `5883033` is a documentation-only follow-up. Independent Agent B review, local macOS Keychain/GitHub-token checks, Docker smoke testing and live Hydrogen verification remain outstanding. The PR branch is 78 commits behind current `main` (209 ahead) and must be synchronized before final integration. Updated #154 with this evidence and remaining work; no PR #155 source changes or review state were altered.
- Stale status corrected: merged PR #157's description still said it was a draft and unmerged. Appended a dated merge-status correction without changing its historical implementation/validation record.
- Roadmap check: #20 correctly leaves #135 open and marks #30 complete; #22 correctly leaves #19 and #133 plus the remaining provider tier/capability/quota tasks open while #71/#72/#75/#67 are complete; #25 correctly leaves #151 open. The partial issues updated in #158 (#33–#39, #51, #64–#70, #87 and #117) were spot-checked; their status notes correctly retain unfinished acceptance criteria. No parent checkbox was changed on the strength of partial work.
- No additional duplicate issue was found in this range. Confirmed distinct scopes include #133 model recommendations versus #135 execution runtime, #109 in-product delegation versus #151 maintainer-operated collaboration, and #151 pilot/workflow versus #148 execution architecture documentation. Historical per-PR test counts remain snapshots; no new runtime tests were run in this GitHub-only audit.

## 2026-12-07 — Agent A follow-up: documentation PR freshness and #151 pilot

- Rechecked PRs #148 and #153 and issue #151 against current `main` at `1c0aeb930c796a217706c98869a11a6488f2a238`.
- PR #153 received Agent B's independent re-review at `e7faff16845203fc005f26069ea1aa3fed56239d`; the five findings were reported resolved, all inline threads are resolved, and Actions run 47724839753 passed. The review is a COMMENT, not an APPROVE. Current comparison is 3 commits ahead / 150 behind and GitHub reports `mergeable=false`; the old review does not cover current `main`.
- PR #148 compares as 4 commits ahead / 152 behind and is not mergeable against current `main`. Its distinct remaining content is absent from main: #30 execution lifecycle/recovery updates in architecture and data-flow docs, the #30 dated log entry, and the general issue-completion gate in the docs index. Reconcile this scope on current main rather than merging the stale branch.
- Agent B has posted a kickoff for the #149 two-session recovery pilot under #151, but no later completion checkpoint is recorded. The kickoff's local-worktree path/branch/commit are historical evidence only and must be revalidated by the maintainer. Keep #151 open until the actual handoff/recovery pilot and local acceptance are demonstrated.
- #19 remains a distinct open provider-adapter architecture objective; provider credentials/onboarding from #130 are only groundwork.
- No branch was rebased or rewritten, no PR was merged, and no application source code or runtime tests were changed/run in this GitHub-only status refresh.

## 2026-12-07 — Issue #130 provider setup and credential audit

- Audited merged PR #130, its changed files, the related issues #19, #71, #72, #75 and #128, Phase 3 parent #22, and the current provider implementation and documentation on `main`.
- Duplicate triage: #130 explicitly supersedes #128, which is closed. No separate open duplicate for provider discovery or API-key management was found. #19 is a broader adapter-architecture objective, not a duplicate of #130.
- Completion check: #130 is already merged (November 26, 2026). Its setup/validation, onboarding and configuration-management scopes correspond to completed #71, #72 and #75. Parent #22 already checks all three as complete; #19 correctly remains unchecked/open.
- Current implementation: provider credentials are validated against fixed provider endpoints with local same-origin restrictions; provider configuration supports validated import/export without secrets; session credentials remain the default; opt-in native macOS Keychain persistence is now implemented with session → Keychain → environment credential precedence. The relevant configuration, credential and keychain test modules are present.
- Remaining roadmap scope: #19 still requires a normalized provider-adapter registry. `providers.py` continues to keep provider-specific descriptors and route client/catalog behavior through provider IDs; the accepted adapter contract for identity, credential validation, catalog discovery, capabilities, quota scope and client creation is not yet complete. #19 was updated to record completed groundwork and this remaining scope.
- Documentation drift corrected: `docs/PROVIDER_CREDENTIALS.md` no longer claims that persistent OS-backed storage is wholly unimplemented; it now distinguishes temporary session credentials from opt-in macOS Keychain storage and its platform limitation. README setup guidance now documents both the in-app flow and the optional `.env` route.
- No Phase 3 checklist change was needed. The historical PR #130 description was left intact as a record of the limitations and validation state at its November 26 merge; the later Keychain implementation is recorded in current documentation instead. This was a documentation/roadmap audit; no runtime test suite was run.

## 2026-12-07 — Agent B issue and roadmap maintenance audit (#1–#130)

- Reviewed the live issue records in #1–#118 and cross-checked the numbered pull requests #119–#130, the six parent roadmap issues (#20–#25), README, feature guide, data-flow guide and current development log against the repository's `main` branch.
- Duplicate triage: #62 duplicates the Phase 2 parent #21 and is already closed with reason `duplicate`; #83 duplicates #82 and is likewise already closed. Similar-looking scopes were retained where they are intentionally distinct, including in-product delegation (#109) versus maintainer-operated agent handoff (#151), using the app on phones (#113) versus developing from phones (#118), and reminder behavior (#50) versus scheduler infrastructure (#110).
- Completion/status drift: #30 remains open although PR #147 merged its durable run/event, progress UI, approval correlation and recovery implementation; the #20 checklist also still marks #30 incomplete. The #20 checklist leaves closed issues #3, #4 and #115 unchecked; #114 was already checked. The #25 checklist leaves closed issue #105 unchecked. Conversely, #23 marks #86 complete even though #86 remains open and its full application-level settings/layout/workflow export and import scope is not complete.
- Partial work requiring issue-description reconciliation: #33–#36 have existing readers/parsers and Office preview work (including PRs #141, #145 and #146), but the shared bounded reader and the remaining format-specific behavior are unfinished. #37–#39 already have document/spreadsheet/presentation creation paths; their existing-file editing requirements remain. #117 has PDF staging/verification and native preview work (#138, #141, #145, #146), while chat-level write-failure handling and end-to-end artifact confirmation remain. #51 has Decimal calculations, grouped totals and bounded unit conversions from PR #143; live chat invocation and tabular sorting remain. #66 has quota-source/provenance display work from PR #140, but the normalized quota contract remains. #64–#70 have provider catalog/capability improvements, including PR #157, but explicit tier enforcement and the shared capability-registry requirements remain. #87 can build on the persisted execution-event foundation from PR #147; searchable/paginated activity history remains.
- Testing/documentation drift: current CI and the development log record 231 passing tests, but the Tests section of `docs/FEATURE_GUIDE.md` still describes the repository as lacking a comprehensive automated suite. `docs/DATA_FLOW.md` still describes Google Tasks as read-only although the approved create/update/delete workflow is implemented and issue #115 is closed. Issue #99's portable-context checklist references PR #134, which remains unmerged; consolidated PR #153 is also still open, so those proposed files are not yet part of `main`.
- Issues #5, #101 and #103 remain open appropriately: the growing offline suite and catalog fixtures do not establish a successful live inference probe for every listed model or complete all cross-layer regressions. #86 also remains open appropriately; the parent roadmap's completion mark is the inconsistency.
- #119–#130 are pull requests rather than issue records (GitHub shares the issue/PR number space); all were inspected as implementation evidence. No issue was closed/reopened, and no issue body or parent-roadmap checkbox was edited during this audit. This entry and the priority refresh are the only intended repository changes.

## 2026-12-07 — Apply Agent B issue-audit corrections

- Closed #30 as completed after confirming merged PR #147 delivered durable run/event persistence, progress reporting, approval correlation and recovery. Added the implementation evidence to the issue and checked its item in parent #20.
- Corrected parent roadmap checklists: checked completed #3, #4 and #115 in #20 (the #114 item was already checked); checked completed #105 in #25; removed the incorrect completed mark from still-open #86 in #23.
- Updated the open, partially implemented issues #33–#39, #51, #64–#70, #87 and #117 with dated implementation evidence and explicit remaining acceptance scope. None of these broader issues was closed on the strength of partial work.
- Reconciled `docs/FEATURE_GUIDE.md` with the automated `scripts/check.py` / GitHub Actions regression workflow and the latest recorded 231-test run. Reconciled `docs/DATA_FLOW.md` with the approved Google Tasks create/update/delete path.
- Re-fetched the updated issue and documentation records after writing. The only repository files in PR #158 remain documentation files; issue and roadmap metadata updates were applied directly through GitHub.


## 2026-12-07 — Restore dynamically available agent-capable models

- Replaced the six-ID Gemini allowlist with account-specific Gemini API discovery: include general-purpose Gemini models and hosted Gemma 4 models when ListModels advertises generateContent, using baseModelId for the generation request. Retained the explicit account exclusions for Gemini 3.8 Flash and 3.7 Flash; filter specialist image-generation, live/audio, TTS, transcription, embedding, and other non-chat endpoints.
- Replaced Groq's short model allowlist with the active IDs returned by the authenticated Models API. Groq chat models are treated as tool-capable; specialized audio, transcription, guard, and Orpheus endpoints and explicitly inactive entries stay hidden. Expanded recognized vision support to Qwen 3.8 27B and Muse Spark Open alongside the already supported Meta vision models.
- Query OpenRouter's own catalog for text-output models advertising the tools parameter. Retain zero-cost text chat models even when image input is separately priced, and mark that image capability unavailable instead of dropping the whole model.
- Applied the same provider eligibility rules to free-model discovery and provider recommendations. Added regression cases for Gemini 4, Gemma 4, Groq MiniMax/Qwen/Muse Spark, OpenRouter vision pricing, and the explicit unavailable/specialist exclusions.
- GitHub Actions Project checks #648 passed on implementation commit `1d389757a3dfe5145044b6f8aaebf1ef44ecf468` (230 tests). Documentation/index regeneration is part of this follow-up.

## 2026-12-07 — Complete provider catalog compatibility audit

- Replaced static provider model allowlists with authenticated account catalogs: active Groq Models API IDs, the OpenRouter text-output/tool-capable catalog, and Gemini's paginated native ListModels response intersected with the paginated OpenAI-compatible model list actually used by this app.
- Preserve all OpenRouter paid and free compatible chat models in the main provider picker. Keep zero-priced text models in the separate free-model discovery view; image/file-specific pricing changes the capability flag rather than hiding otherwise usable text chat.
- Respect OpenRouter's actual retirement date: expired or explicitly deprecated models are hidden, while models with future announced retirement dates remain selectable until retirement.
- Gemini excludes only the exact account-reported failing IDs `gemini-3.8-flash` and `gemini-3.7-flash`; distinct models such as a live-listed Flash-Lite variant are not dropped by a broad prefix rule. Canonical `baseModelId` is matched against the app-compatible endpoint's paginated list.
- Retain Groq models according to the authenticated active-model list and documented tool support; add image capability for Qwen 3.6/3.8 and Muse Spark Open when those IDs remain active for the account.
- Added regression coverage for paid OpenRouter models, image-priced text chat, expired versus future retirement, Gemini compatibility-list pagination, and active Groq model capability variations. GitHub Actions Project checks #725 passed on implementation commit `1fbd28484c713fcdf128f15c3d6fee5f2be2946a` (231 tests).

## 2026-11-18 — Day 6 documentation system

- Created a standard-library repository index generator.
- Generated repository inventory, function/symbol index and Python import dependency map.
- Included tracked and visible untracked files while excluding local secrets, databases, Finder metadata, generated output, caches and dependency directories.
- Documented architecture, data flows, feature ownership and cleanup observations.
- Identified `auth.py` as untracked and not integrated into the active FastAPI route path.
- Confirmed `static/service-worker.js` is served by the application.
- Recorded `dist/backend` as a tracked packaged runtime artifact.
- Documentation review and validation remain required before closing issue #116.

## 2026-12-06 — Coding runner cancellation and recovery hardening

- Host subprocess timeout/cancellation now terminates the complete process group, preventing child processes from surviving or holding inherited output pipes open.
- Cancelled/failed coding runs now return the latest checkpoint ID when the checkpoint was successfully saved, allowing the UI to reload resumable work.
- Added offline regression tests for bounded subprocess output, descendant cancellation and checkpoint-ID recovery.
- Expanded the opt-in Docker smoke test to check host sentinel isolation, symlink rejection, network isolation, nonzero command exits, cancellation and container removal.
- Validation of these follow-up changes is pending GitHub Actions; the real Docker smoke test and live Gemini issue run still require the maintainer's Mac and configured provider account.



## 2026-12-06 — Issue #149 purposeful clarification integration

- Added provider-agnostic intent assessment using the chat request's already-selected provider client and model; the bounded assessment request has no tools or actions.
- Added deterministic recovery of answers to pending single-question clarification turns, preserving the original request and accumulated answers.
- Clarification-only turns are persisted as ordinary assistant messages and bypass execution-run creation; assessment failures fail open to the existing chat path.
- Successful assessment token usage is included in provider request, daily token, and turn usage records when the selected provider returns usage metadata.
- Added focused module and route integration tests, including a regression for generic assistant closing questions.
- The initial remote CI run passed 143 tests; follow-up review identified options-bearing recovery, new-task isolation, document continuation, and malformed optional-usage edge cases.
- No local Mac tests or filesystem operations were performed.
## 2026-12-06 — GitHub and workplace-memory coding bridge

- Added a repository-scoped GitHub REST broker with macOS Keychain credential storage, bounded responses, fixed-host requests, redirect rejection and commit-pinned source snapshots.
- Added local coding-mode connection/status/disconnect and authenticated issue retrieval endpoints; GitHub reads fall back to the local committed snapshot when no connection is configured.
- Added per-run opt-in retrieval of project-specific workplace conversation excerpts with credential redaction; retrieved content is explicitly treated as untrusted historical evidence.
- Added coding-mode UI controls for GitHub connection, selecting remote source snapshots and opting into workplace memory.
- The isolated worker still receives only an allowlisted source snapshot and selected context, never the GitHub token. No automatic merge or direct live-checkout mutation is enabled.
- GitHub Actions `Project checks` passed on commit `db34018a13bf1950cf3a513c5f41854430606a88`.
- Opened draft PR #155 against `feature/flash-lite-coding-mvp` (stacked on PR #136); deliberately not targeted at `main` because the coding MVP is still under review.

## Updating this log

Add dated entries for meaningful architecture, documentation, validation and maintenance changes. Keep implementation details in the relevant feature documents.

## 2026-12-06 — Issue #149 clarification recovery follow-up

- Started isolated branch `agent-b/issue-149-recovery-v2` from the independently reviewed follow-up commit.
- Replaced phrase-only task detection with context-sensitive handling for common new-task openings and imperative format/style answers that directly answer the pending question.
- Tightened persisted options parsing to require two to four distinct, non-empty slash-separated choices within the emitted length bounds.
- Added regressions for reminder creation, alternate booking phrasing, imperative memo-format answers, malformed options suffixes, and unsaved document retry restoration.
- GitHub Actions Project checks run #387 passed all 156 tests on commit `7ffde9238544d8a36e537ea24d790305ef2b622d`; no local Mac tests or filesystem operations were performed.

## 2026-12-07 — Issue #149 clarification recovery revision 3

- Started isolated branch `agent-b/issue-149-recovery-v3` from the reviewed recovery revision 2 head.
- Tightened deterministic recovery: only short answer-like fragments and explicit format answers are attached immediately. Longer or uncertain declarative turns fall through to the already-selected model assessment instead of being silently appended to stale context.
- Extended the bounded model assessment contract with an `answer` decision. The selected model may confirm a direct answer only when the transcript contains a recoverable pending clarification; otherwise the turn proceeds normally.
- Restricted format-answer matching to explicit format/style/tone/length/structure questions, avoiding incidental matches such as “Which report are you referring to?”
- Aligned model option validation with the persisted 180-character `Options:` suffix limit.
- Expanded cancellation recognition for “Stop working on that” and “I don't need this anymore”.
- Added regression tests for the reported new-task variants, unrelated memo/report case, cancellation, model-confirmed clarification answers, and aggregate options length.
- Remote CI pending; no local Mac tests or filesystem operations performed.


## 2026-12-06 — Chat history and provider picker usability

- New chats are client-side drafts until the first message is sent; history refresh no longer creates a persisted empty conversation. History listing removes legacy empty placeholders only when they have neither messages nor execution records.
- Conversation summaries are generated as metadata in the existing intent-assessment request, persisted with user turns, and refreshed as the discussion evolves. A one-time storage migration shortens legacy titles that copied the opening prompt.
- Simplified chat and developer workspace copy, removed long tool descriptions and raw parameter schemas from the tool explorer, and retained explicit external-sharing and isolated-execution approvals.
- Set Google Gemini as the primary provider and Gemini 3.5 Flash-Lite as its fixed default. Applied a reviewed allowlist and live API availability check to Gemini/Groq chat pickers and free-model discovery; excluded the reported-unavailable Gemini 3.8/3.7 IDs and non-chat endpoints.
- Added regression tests for summary persistence, legacy title migration, empty-history cleanup, and Gemini model-catalog eligibility. GitHub Actions Project checks #634 passed on code commit `b65392a9247cd726f80fd62d034f53afb00f68eb` (228 tests).

## 2026-12-07 — Issue #149 clarification recovery revision 4

- Tightened deterministic continuation to accept only single-token answer fragments, exact emitted option choices, simple yes/no responses, and explicit format answers that match the pending question.
- Multiword free-form replies now fall through to the already-selected model for question-aware classification; this prevents short elliptical requests such as “A flight to Paris, please” from being silently attached to stale clarification context.
- Added regressions for short independent flight/hotel requests, model-confirmed answers with accumulated prior answers, and exact 180/181-character options serialization boundaries.
- Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 5

- Started isolated branch `agent-b/issue-149-recovery-v5` from the independently reviewed revision 4 head.
- Made deterministic single-token recovery question-aware: only recognized values for explicit role, seniority, and programming-language slots remain on the fast path; uncertain values fall through to the selected model.
- Restricted deterministic yes/no recovery to grammatically binary pending questions. Exact persisted options and contextual format answers remain supported.
- Added regressions for unrelated `Weather`, `No`, and `Yes` replies after an open-ended role question, plus valid `Internship`, `Python`, and binary-question answers.
- Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 6

- Started isolated branch `agent-b/issue-149-recovery-v6` from independently reviewed Revision 5.
- Tightened the deterministic yes/no fast path: auxiliary-led polar questions remain eligible, while questions containing explicit alternative markers (`or`, `either`, `versus`, `vs.`, or `/`) are routed to selected-model assessment.
- Added regressions for yes/no replies to revision-versus-targeted-suggestions, email-versus-memo, and summarize-versus-rewrite questions, plus positive yes/no coverage for a genuine polar question.
- Revision 5 remains unchanged. Remote CI verification pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 7

- Started isolated branch `agent-b/issue-149-recovery-v7` from independently reviewed Revision 6.
- Refined the alternative-choice detector so a substantive `or` still blocks deterministic yes/no recovery, while the conventional polar construction `or not` remains eligible.
- Preserved exclusions for `either`, `versus`, `vs.`, and slash-separated alternatives.
- Added positive Yes/No regressions for “Would you like me to proceed or not?”, its comma variation, and “Should I continue or not?” Existing negative alternative-choice regressions remain unchanged.
- Revision 6 remains unchanged. Remote CI and independent review pending; no local Mac tests or filesystem operations performed.

## 2026-12-07 — Issue #149 clarification recovery revision 8

- Replaced the permissive or-not exception with a terminal-clause check: deterministic yes/no recovery accepts one or-not only when it consumes the rest of the pending question, apart from terminal punctuation.
- Any non-terminal or-not phrase, a second disjunction, or existing either / versus / slash alternative marker remains ineligible for deterministic yes/no attachment and falls through to selected-model assessment.
- Added negative regressions for the reviewed full-revision-or-not-a-summary counterexample and a question that continues with a second alternative; preserved the six terminal or-not positive combinations and existing alternative-choice negatives.
- Revision 7 remains unchanged. Exact-head remote CI and independent review pending; no local Mac tests or filesystem operations performed.

## 2026-12-06 — Gemini 4 Hydrogen coding-model integration

- Registered `gemini-4-hydrogen` in the dedicated coding model catalog only; ordinary chat model discovery hides it. Preserved Gemini 3.5 Flash-Lite as the default.
- Exposed Hydrogen separately as a paid, tool-capable coding candidate only when the configured Gemini API key can currently discover it.
- Added a host-side CountTokens preflight and per-run USD budget reservation using Google's published Hydrogen rates; paid inference is blocked when preflight fails or the reservation exceeds the user-approved budget.
- Added conservative settlement for missing usage telemetry and uncertain request outcomes; no silent paid fallback.
- Added model-selection, paid-approval and budget controls to the coding UI, plus offline tests for request token conversion, budget enforcement and paid-model authorization.
- GitHub Actions `Project checks` passed on integration commit `65e9b790eab948aef93881291a730d0cf729a936` (161 unit tests, including the Hydrogen provider-visibility, paid-selection, token-budget and GitHub/memory tests).
- Live Gemini API-key/model-discovery and inference testing still requires running the updated local checkout with the user's configured Gemini credential.

## 2026-12-06 — Coding route worker compatibility

- Added backward-compatible defaults for the GitHub source, workplace-memory, and paid-model options in `run_worker`.
- Preserved the original six-argument worker call interface while keeping workplace memory and paid inference disabled by default.
- The existing cancellation/checkpoint-recovery route regression passes after the change.
- Full integration validation remains pending.


## 2026-12-06 — Canonical document-root validation

- Normalized the configured document root before resolving and checking document paths, including browser listings and preview-relative paths.
- Normalized the configured Mac home root before validating generated-document destinations.
- Preserved containment checks for traversal and symlink escapes; no additional filesystem locations were allowed.
- All 8 document-generation regression tests passed, including temporary-root previews, downloads, PDF creation and failure preservation.


## 2026-12-07 — PR #155 security remediation

- Restricted Gemini 4 Hydrogen at the ordinary chat and extension-assessment API boundaries; the dedicated coding route retains its explicit approval and per-run budget checks.
- Expanded workplace-memory redaction for authorization headers, structured credential assignments, common provider keys, JWT-like values and PEM private-key blocks.
- Changed project-memory eligibility from conversation-title heuristics to explicit per-message project markers, preventing unrelated messages in mixed-topic conversations from inheriting project eligibility from their title.
- Changed GitHub token input to a secret type and moved length validation into the endpoint so invalid-length credentials receive a fixed error without echoing the submitted value.
- Added targeted regression tests for the paid-model boundary, memory redaction and per-message project scope, and GitHub credential validation. Remote CI and full-suite validation are pending; no local Mac tests were run.

## 2026-12-06 — PR #155 independent security re-review fixes

- Replaced provider-specific Hydrogen blocking with canonical model-identity detection, covering provider-qualified OpenRouter aliases before ordinary chat intent assessment, extension planning, or inference.
- Replaced message-text project markers with an explicit messages.project_key association. The chat composer exposes a one-turn, opt-in checkbox; only that tagged turn's user and assistant messages are eligible for workplace-memory retrieval. Existing history is not backfilled.
- Redaction now processes the complete message before excerpt clipping, handles escaped quoted credential values, YAML block scalars, AWS secret-access-key fields and unterminated PEM blocks, and sanitizes returned titles and query text.
- Added regressions for OpenRouter model aliases, final memory-result redaction, quoted-marker isolation, and persistence of message-level project metadata.
- GitHub Actions Project checks run #628 passed the complete 255-test unittest suite on commit `6af350a111fe63a699b1cc3a20027ead72fce010`. The run exercised the changed source and regression tests; no local Mac tests or live paid inference were performed.

## 2026-12-07 — PR #155 second security re-review fixes

- Extended workplace-memory YAML scalar handling to consume numeric indentation indicators and either ordering of indentation/chomping indicators; added final-result tests for `|2-`, `>4+`, `|-2`, `>+4` and ordinary block indicators.
- Changed the GitHub connect endpoint to parse and validate request JSON internally, discard Pydantic validation details, and return fixed non-echoing errors for malformed JSON, arrays, objects, missing/null values and out-of-range strings. Added HTTP-level tests, including valid-token pass-through.
- Consumed the one-turn project-memory checkbox before provider and image validation, preventing early returns from leaving an association armed for a later turn. Added frontend source-order regression tests for the reported early-return paths.
- Applied canonical Hydrogen identity checks to coding-route selection, free-model discovery, coding-chain authorization and pre-dispatch validation. Only the exact Gemini Hydrogen paid route is permitted; provider-qualified aliases are excluded from free candidates.
- Added a populated legacy SQLite migration test verifying existing message content, images and documents survive the additive project-key migration.
- GitHub Actions Project checks run #676 passed the complete 272-test unittest suite on source/test commit `e11cfeee6f68d2acaf9b4f7e048cf566957bf773`. No local Mac, live paid inference, real GitHub-token connection, or browser automation test was performed.


## 2026-12-07 — PR #155 YAML block-scalar redaction follow-up

- Expanded credential-key block-scalar redaction to quoted YAML mapping keys and value-node anchor/tag properties, including either anchor/tag ordering.
- Added direct-redaction and final workplace-memory-result regressions for quoted keys, anchors, tags, and combined anchor/tag headers.
- GitHub Actions Project checks run #737 (run ID `47897173752`) passed the complete 274-test suite on PR head `32133c4ccd9af0ce40d118ce44fdd4b3ea7e76cd`; the updated source and regression tests were committed in `738b68ddf1ac1664f5e902e9ecfddd328c6e29cc`. No local Mac or browser automation was run.


## 2026-12-07 — PR #155 YAML credential redaction and GitHub documentation correction

- Replaced the restricted YAML block-scalar regular expression with a bounded,
  indentation-aware line scanner for credential mapping keys.
- Added support for quoted keys, key-node tags and anchors in either order,
  explicit mapping keys, sequence mappings, value-node properties, literal and
  folded block styles, indentation/chomping indicator orderings, and header comments.
- Scalar termination now uses explicit or inferred content indentation and stops
  before the first outdented nonblank sibling mapping entry.
- Credential scalar values are replaced with a quoted redaction marker before
  generic credential patterns, excerpt offset calculation, and excerpt clipping.
- Added direct-redaction and complete workplace-memory retrieval regressions for
  the four confirmed bypasses, the original quoted/anchor/tag cases, sequence
  mappings, CRLF, blank lines, tabs in scalar content, multiple nested scalars,
  and preservation of unrelated sibling fields.
- Corrected coding-mode and data-flow documentation for optional Keychain-backed
  GitHub authentication, pinned remote snapshots, local committed-source fallback,
  worker credential isolation, separate publish/PR approvals, and no automatic merge.
- Validation: workplace-memory security suite — 23 passed; workplace-memory integration — 2 passed; storage regressions — 5 passed; complete project check (`.venv/bin/python scripts/check.py`) — 283 passed. `git diff --check` passed. Repository indexes regenerated successfully; all 135 tracked files have purpose descriptions.

## 2026-12-07 — PR #155 continuation-line YAML block-scalar redaction

- Confirmed a credential-redaction bypass where an empty credential mapping
  value was followed by an indented literal or folded block-scalar header.
  The previous scanner redacted the mapping line but left both the first
  scalar line and continuation lines visible.
- Extended the bounded line scanner to recognize continuation-line block
  scalar nodes after empty credential values, including valid anchor and tag
  properties and literal (`|`) and folded (`>`) styles.
- Explicit scalar indentation is now calculated relative to the actual
  continuation header. Scalar bodies, including blank lines, are consumed
  without crossing the first outdented nonblank sibling. The replacement is
  a quoted YAML redaction marker, and the scanner still runs before generic
  credential patterns.
- Added four security regression methods covering the exact reported example,
  folded style, explicit mapping keys, nested credentials, tag/anchor
  properties, `|2-` and `>+2` header-relative indentation, CRLF and blank
  lines, sibling preservation, and complete workplace-memory retrieval.
- Ruby Psych validated the original continuation-header fixtures and the
  redacted output fixtures, including LF and CRLF cases. PyYAML was not
  installed in the project virtual environment.
- Validation results: workplace-memory security suite — 27 tests passed;
  complete project check (`.venv/bin/python scripts/check.py`) — 287 tests
  passed; `git diff --check` passed. Repository indexes regenerated
  successfully, and the generated function index includes both new helpers.
- No commit, push, rebase, or merge was performed.

## 2026-12-07 — PR #155 B2-01 minimum-indentation continuation correction

- Corrected continuation block-scalar boundary calculation to use the
  credential mapping's indentation as the scalar parent. The continuation
  header's indentation is used only to locate the header; explicit indentation
  indicators are relative to the mapping parent.
- Added fail-closed handling for malformed indented continuation headers
  beginning with a block-scalar indicator, redacting the ambiguous indented
  subtree without consuming outdented sibling mappings.
- Added direct and complete-retrieval regressions for minimum-indentation
  literal/folded scalars, nested mappings, explicit indicators, properties,
  sequence mappings, explicit mapping keys, CRLF, blank lines, malformed
  indicators, and preservation of sibling fields.
- Extended explicit mapping-key handling to support an empty `:` value followed by a continuation block scalar, with direct-redaction, complete retrieval, and Ruby Psych regressions.
- Validation: workplace-memory security suite — 33 passed; complete project check — 293 passed; Ruby Psych — 9 original/redacted fixture pairs parsed successfully, including the explicit-key continuation form; `git diff --check` passed; repository indexes regenerated successfully.

## 2026-12-07 — PR #155 B2-01 property-only continuation and explicit-key follow-up

- Extended continuation block-scalar recognition to handle YAML anchor/tag properties occupying separate continuation lines before the literal or folded block indicator. The shared redactor removes these properties and the scalar body for ordinary mappings, sequence mappings, and explicit mapping keys.
- Added fail-closed handling for malformed continuation headers containing unterminated YAML verbatim-tag prefixes followed by a block indicator.
- Corrected explicit mapping-key handling when the `:` value consists only of anchor/tag properties. The scanner now routes this form through the shared continuation redactor instead of leaving the block-scalar body exposed.
- Added three security regression tests covering property-only continuation lines, malformed verbatim-tag continuation headers, and complete workplace-memory retrieval for ordinary and explicit-key cases.
- Ruby Psych 3.1.0 successfully parsed all four original/redacted fixture pairs. The redacted outputs contained no fixture secret markers.
- Validation: complete project check (`.venv/bin/python scripts/check.py`) — 296 tests passed; `git diff --check` passed; repository indexes regenerated successfully (135 inventory entries).
- No commit, push, rebase, or merge was performed.

## 2026-12-07 — PR #155 B2-01 multiline YAML values, flow collections, and aliases

- Extended credential-value boundary detection to cover multiline plain and
  quoted scalars, flow sequences and mappings, including closing delimiters
  outdented relative to the credential key.
- Extended alias analysis to find credential aliases nested in flow collections,
  mappings, sequences, and multiline values. Anchor definitions referenced by
  credential values are redacted so the secret cannot remain exposed elsewhere
  in the retrieved memory.
- Added fail-closed handling for property-only continuation values, multiline
  explicit mapping keys, malformed anchor/tag combinations, and tab-indented
  continuation headers. Quoted and commented alias-like text remains unchanged.
- Added direct-redaction and complete-retrieval regressions for the reported
  cases, including outdented flow delimiters and aliases nested inside flow
  collections. The workplace-memory security suite now contains 50 tests.
- Ruby Psych validation: all eight continuation/flow/tab fixtures produced
  parseable redacted YAML with no surviving fixture secrets. The six valid
  original fixtures also parsed; the two deliberately malformed tab-indented
  originals were rejected while their redacted outputs parsed successfully.
  The additional eight flow/alias fixtures also passed original and redacted
  YAML parsing.
- Validation: workplace-memory security suite — 50 passed; complete project
  check (`.venv/bin/python scripts/check.py`) — 310 passed; Python compilation
  and `git diff --check` passed. Repository indexes are regenerated below.
- No commit, push, rebase, or merge was performed.

## 2026-12-07 — PR #155 B2-01 F6–F8 adversarial redaction fixes

- Corrected flow-collection boundary scanning to preserve single- and
  double-quoted scalar state across physical lines, including escaped double
  quotes and doubled single quotes. Delimiters inside multiline quoted
  scalars no longer terminate credential redaction.
- Replaced untyped flow-depth counting with a typed closing-delimiter stack.
  Mismatched or unterminated flow collections now fail closed through the
  end of the input instead of exposing ambiguous continuation content.
- Unified YAML and generic credential-key recognition for compound provider
  and header-prefixed names, including openai_api_key, google_api_key,
  provider_api_key, x-api-key, and x-auth-token. YAML block values are
  replaced as complete nodes rather than partially matching a header suffix.
- Updated anchor/alias indicator scanning to preserve quote and comment
  state across physical lines, preventing multiline quoted alias-like text
  from being treated as a real alias.
- Added seven security regressions covering direct redaction and complete
  retrieval for multiline quoted flow values, mismatched delimiters,
  prefixed credential fields, and preservation of unrelated anchor definitions.
- Validation: workplace-memory security suite — 57 passed; complete project
  check (scripts/check.py) — 317 passed. Ruby Psych parsed all three F6–F8
  redacted outputs; the malformed F7 original was rejected and its redacted
  output parsed. Six additional adversarial multiline quote, nested delimiter,
  alias, and comment fixtures passed redacted parsing. Five generic prefixed
  assignment probes passed. Python compilation passed.
- No commit, push, rebase, or merge was performed.

## 2026-12-07 — PR #155 B2-01 explicit-key and anchor-scope hardening

- Made unexpected closing delimiters in credential values fail closed through end of input, including closers encountered before any flow collection opener.
- Extended explicit-key recognition across folded and backslash-continued quoted key lines, and resolve scalar aliases used as explicit credential keys.
- Changed credential alias analysis to target the exact preceding anchor definition in the same YAML document. Repeated anchor names now resolve to the latest preceding definition without redacting an unrelated definition in another document or an earlier shadowed definition.
- Restrict document-boundary recognition to column-zero YAML indicators so indented `---` and `...` text inside block scalars cannot split anchor scope.
- Added direct-redaction and complete retrieval regressions for unexpected closers, multiline quoted explicit credential keys, alias-based explicit credential keys, document-scoped/redefined anchors, and multiline quoted alias lookalikes.
- Validation pending on the updated PR branch; no source snapshot changes outside the ten reviewed PR #155 files.

- Excluded indented block-scalar and plain-scalar continuation text from anchor token discovery, and restricted document separator recognition to column zero. Added retrieval regressions for anchor/alias-looking scalar text that previously could shadow the real credential anchor.

- Applied the same scalar-continuation mask while scanning aliases inside credential values, preventing multiline plain-scalar text that resembles `*alias` from redacting unrelated anchor definitions.

- Masked scalar content in inline explicit mapping values as well, preventing anchor-looking text in an explicit-key block scalar from shadowing an actual credential anchor elsewhere in the document.

- GitHub Actions Project checks run #789 executed the full 330-test suite on the first hardening head. The two failures were overly strict assertions that expected quoted alias-looking text inside a credential value to remain visible; the redactor correctly removed the entire credential node. Removed those incorrect assertions. Further scalar-scope and explicit-key regressions were added after that run; a successful check on the latest head is still pending.

- Validation: GitHub Actions Project checks run #796 executed `python scripts/check.py` on the final source and regression-test changes. Python source compilation and static JavaScript `node --check` passed; the complete project suite ran 332 tests and passed. The run completed successfully before this documentation-only validation entry.

## 2026-12-07 — PR #155 B2-01 Agent B follow-up YAML redaction hardening

- Resolved ordinary implicit YAML alias mapping keys by resolving `*alias` keys against the preceding scalar anchor value before credential-key classification. Credential values under alias-resolved keys now follow the same redaction path as ordinary and explicit credential mapping keys.
- Extended scalar-content masking to plain-scalar continuations belonging to separate-line explicit mapping keys. Anchor- and alias-looking text inside those continuations is no longer treated as YAML structure and cannot shadow a genuine credential anchor.
- Added fail-closed recognition for unterminated quoted explicit credential keys and conservative handling of malformed block-scalar headers whose following content is not an unambiguous sibling YAML node.
- Expanded credential-key separator recognition to cover quoted whitespace- and dot-separated names such as `api key` and `api.key`, while retaining underscore, hyphen, vendor-prefix, and header forms.
- Added direct-redaction and complete workplace-memory retrieval regressions for all five Agent B findings. The security suite now contains 74 test methods.
- Validation: GitHub Actions Project checks run [#802](https://github.com/Yang-128/my-ai-agent/actions/runs/47954486048) passed on remediation commit `c086e8dda8388b56a03428e69927bec2aabad06b`. The workflow executed `python scripts/check.py`; the complete project suite reported 334 tests and passed. The workflow also completed Python compilation and JavaScript syntax checks successfully.
- The implementation remains a bounded scanner, not a complete YAML parser or comprehensive secret detector. PR #155 remains open and draft; no merge or approval was performed.

## 2026-12-07 — PR #155 B2-01 YAML flow-mapping alias-key hardening

- Extended alias-key recognition beyond block mappings to YAML flow mappings, including inline values (`config: {*k: value}`) and continuation flow nodes under empty mapping values. The scanner resolves the alias against the preceding scalar anchor value and redacts the containing flow-mapping node before retrieval clipping.
- Added inline and continuation flow-map alias-key cases to both direct-redaction and complete workplace-memory retrieval regression matrices. The security test module still contains 74 test methods; the expanded matrix now covers seven Agent B follow-up categories plus the flow-map variants.
- The first flow-map test run exposed that the existing indicator tokenizer included an adjacent mapping colon in the alias token. The scanner now treats that adjacent colon as the flow-map key/value separator while retaining the alias name for anchor lookup. The retrieval regression was also corrected to evaluate each fixture independently of the API's five-result cap.
- Validation: GitHub Actions Project checks run [#819](https://github.com/Yang-128/my-ai-agent/actions/runs/47955625315) passed on commit `c175354f1fd3e8170bda3a5c6af4c7f10f40ddf7`. The complete `python scripts/check.py` workflow reported 334 tests and `OK`; Python compilation and JavaScript syntax checks passed.
- PR #155 remains open and draft. No review approval or merge was performed.

## 2026-12-07 — PR #155 B2-01 Agent B follow-up anchor and flow-map hardening

- Masked same-line plain-scalar contents before anchor/alias indicator discovery while retaining genuine leading YAML anchor/tag properties. This prevents embedded text such as `harmless &credential decoy` from shadowing a real credential anchor, and preserves the literal description content.
- Reworked flow-map alias-key handling to resolve each alias against the nearest preceding scalar anchor definition by absolute source position and document scope. Same-line redefinitions later in a flow map no longer retroactively alter an earlier alias's target.
- Changed flow-map credential handling from whole-parent redaction to exact value-span replacement. Credential-bearing alias entries are replaced with a redaction marker while unrelated flow-map siblings remain in the sanitized excerpt.
- Removed dash-prefixed sequence-looking lines from the malformed block-scalar sibling whitelist. Ambiguous outdented dash-prefixed content now fails closed through the remaining input instead of being emitted as untrusted scalar text.
- Added generic `token` and `secret` credential keys, including vendor-prefixed variants, while preserving typed markers for recognized provider token formats by applying specific token detectors before the generic assignment fallback.
- Added direct-redaction and complete workplace-memory retrieval regressions for same-line anchor lookalikes, same-line flow-map anchor redefinitions, dash-prefixed malformed block-scalar tails, bare/vendor token and secret names, and preservation of safe entries inside inline/continuation flow maps. The security test module contains 74 test methods.
- Validation: GitHub Actions Project checks run [#856](https://github.com/Yang-128/my-ai-agent/actions/runs/47958286891) passed on implementation/test commit `1b0d200da4b8c91d0e372b0b674991295825f8a7`. `python scripts/check.py` reported 334 tests and `OK`; Python compilation and JavaScript syntax checks passed.
- The scanner remains a bounded YAML-aware redactor, not a complete YAML parser or comprehensive detector for credentials hidden under unrelated field names or arbitrary prose. PR #155 remains open and draft; no merge, rebase, or synchronization was performed.


## 2026-12-07 — PR #155 B2-01 Agent B final YAML redaction hardening

- Extended anchor-value extraction to continuation plain and quoted scalars and literal/folded block scalars. Alias mapping keys now resolve those values within the current YAML document, allowing their credential values to be redacted.
- Replaced alias-only flow-map inspection with recursive flow-node traversal. Ordinary credential keys, nested collection values, alias mapping keys, and aliases inside credential values are handled structurally; alias target definitions are also redacted while unrelated flow siblings remain intact.
- Masked plain scalar keys and values inside flow collections before anchor discovery, preventing embedded anchor-like text from shadowing genuine definitions. Mismatched flow delimiters now cause the ambiguous flow tail to fail closed.
- Made invalid escapes in quoted explicit credential keys fail closed when the recognizable credential-key prefix is present. Tightened malformed block-scalar boundary handling for colon-prefixed tails while distinguishing genuine sequence siblings from outdented dash-prefixed malformed content.
- Added negative-prefix exclusions to generic credential-key matching so identifiers such as `not_a_secret` remain available. Added direct-redaction and complete retrieval regressions for each disclosure path and the two content-preservation cases.
- The security module now contains 76 test methods. The generated function index was refreshed for 62 `workplace_memory.py` symbols and 77 security-test entries (the test class plus 76 methods), with no symbol or line-number mismatches. The feature code map, repository inventory and dependency map do not reference the changed sanitizer symbols or changed paths.
- Validation: GitHub Actions Project checks run [#893](https://github.com/Yang-128/my-ai-agent/actions/runs/47962823430) passed the complete 336-test suite on final documentation/index head `634f5353534400900ec64f22fa4c8c012b154140`. The workflow ran `python scripts/check.py`; Python source compilation and JavaScript syntax checks passed, and unittest discovery reported `Ran 336 tests` followed by `OK`. The earlier run #890 also passed the added quoted-continuation and flow alias-target regression assertions before the documentation/index commits.
- The implementation remains a bounded YAML-aware sanitizer, not a complete YAML parser or comprehensive free-form secret detector. PR #155 remains open and draft; no rebase, synchronization, approval or merge was performed.

## 2026-12-07 — PR #155 B2-01 independent Agent B security PASS

- Recorded Agent B's independent final security re-review of exact PR head `9a513fe04a778abb9b7041a772941238ebf793ae`. Agent B returned **PASS** for B1–B8 and found no remaining disclosure path in the reviewed reproductions or inspected workplace-memory retrieval path.
- Agent B classified F3, F7, F9 and F10 as fixed for the reviewed cases, and confirmed the earlier same-line anchor-shadowing, positional redefinition, dash-prefixed malformed-scalar and flow-map sibling-preservation cases are addressed.
- The reviewer inspected direct-redaction and complete-retrieval regression coverage and confirmed that the exact-head CI run [#894](https://github.com/Yang-128/my-ai-agent/actions/runs/47962988343) completed successfully with 336 tests. The review correctly distinguishes CI execution of production tests from an independent local invocation of `_redact()` or `search_project_memory()`, which was not performed during that review.
- Residual scope remains explicit: the sanitizer is a bounded YAML-aware scanner, not a complete YAML parser or comprehensive free-form secret detector. Retrieval regression fixtures do not individually duplicate every direct-redaction fixture, although both use the shared sanitizer.
- Security disposition: **B2-01 security-remediated on the reviewed head**. This does not clear branch integration. The live comparison still reports 271 commits ahead and 80 behind current `main`; PR #155 remains open and draft with `mergeable: false`.
- No branch synchronization, rebase, approval or merge was performed as part of recording this independent review.

## 2026-12-06 — Premium interface and layout refresh

- Reworked the primary browser workspace into a cohesive premium dark visual system spanning navigation, chat welcome state, composer, conversation messages, usage cards, tools inventory, document browser, dialogs, provider controls, and approval surfaces.
- Replaced emoji-led primary and mobile navigation with consistent inline vector icons; aligned welcome suggestions with the intent-first product direction for everyday tasks.
- Rebuilt the experimental coding page as a responsive developer workspace with a session rail, structured workflow sections, refined forms, clear approval boundaries, and a dedicated proposed-patch review panel.
- Preserved the vanilla JavaScript frontend, all existing coding-page DOM IDs, backend routes, provider configuration, chat orchestration, persistence, and approval behavior. No new runtime dependencies or static assets were introduced.
- Kept the main page at 340 lines and appended the visual layer to the existing stylesheet so existing generated feature-map line references remain stable; no generated repository indexes were changed.
- Validation performed: verified all 49 existing coding-page DOM IDs remain present, and verified the main HTML line count is unchanged. A browser-based visual check and the repository test suite were not available in this remote editing environment; CI verification is pending.

## 2026-12-11 — Prevent draft-PR creation during active coding runs

- Closed a publication race in the local GitHub coding workflow: draft-PR creation now rejects with HTTP 409 whenever any API coding run is active, before reading its checkpoint or invoking GitHub.
- Kept the active-run check, checkpoint/publication binding validation, and GitHub draft-PR operation inside the shared `LOCK`. The coding-run start route uses that same lock, so a new run cannot begin between validation and completion of the PR operation.
- Preserved separate explicit draft-PR approval, issue/checkpoint/revision/snapshot/verification/branch/commit binding, and the existing ability to publish failed or unavailable verification results after explicit approval.
- Added regressions for active-run rejection before checkpoint/GitHub access, completed-run eligibility, and serialization of a new run start behind the draft-PR operation.
- Validation on the supplied source snapshot: 25 focused route, GitHub publication, and repository-index tests passed; generated documentation indexes were regenerated twice and were identical; `git diff --check` and `git diff --cached --check` passed. The uploaded source archive did not include `.venv`; the canonical `.venv/bin/python scripts/check.py` could not be run here. The available system-Python fallback executed 229 tests but could not complete because this environment lacks the `openai`, `mcp`, and `commonmark` dependencies (276 import/runtime errors). No full-suite pass is claimed.

## 2026-12-12 — F-01 final self-review and exact-head validation

- Final implementation candidate: \`3c1b405a19c6dd4b4b61060734d19846a1fd4eff\` on \`feature/coding-github-memory-bridge\`, PR #155, base \`fa1d8f1d89ab0393955f46f8d9467e9c82b1c74d\`.
- GitHub Actions pull-request run [#49032932937](https://github.com/Yang-128/my-ai-agent/actions/runs/49032932937) and push run [#49032929455](https://github.com/Yang-128/my-ai-agent/actions/runs/49032929455) both completed successfully on the exact candidate SHA.
- The focused workplace-memory security suite reported **108 tests, OK**. The complete repository check (\`scripts/check.py\`) reported **481 tests, OK**. The source-check workflow includes Python compilation and JavaScript syntax validation.
- The generated repository indexes were regenerated twice in the workflow, with \`git diff --exit-code\` after each pass across \`REPOSITORY_MAP.md\`, \`DEPENDENCY_MAP.md\`, \`FUNCTION_INDEX.md\`, and \`FEATURE_CODE_MAP.md\`; both comparisons passed.
- Adversarial self-review added one further GitHub branch-reuse invariant: a deterministic branch is reused only when its full allowlisted path set/content and original file modes match the approved snapshot, and every non-allowlisted tree object remains identical to the pinned source tree. Regression tests cover non-allowlisted file tampering, mode substitution and selected-blob tampering.
- Additional compatibility regression coverage verifies the GitHub-unavailable/local-source fallback status remains visible when a pinned source snapshot is used.
- Validation is offline/mock-based for provider, Keychain and GitHub API effects. No live macOS Keychain operation, real GitHub write, Docker runtime-isolation smoke test, or billed Gemini Hydrogen CountTokens/inference transaction was performed. No local \`.venv\` run or local worktree status is claimed because the repository worktree was not mounted in this execution environment.
- The prior Agent B REQUEST CHANGES disposition for F-01 applied to the earlier candidate only. The exact candidate above is awaiting a fresh, independent Agent B review; the previous review or its evidence is not treated as approval of this remediation. PR #155 remains open and draft.


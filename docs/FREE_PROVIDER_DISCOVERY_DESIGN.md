# Daily Free-Provider Discovery and Verification

## Objective

Replace the current narrow, registry-led free-provider catalogue with a source-agnostic discovery and verification pipeline. The system must discover providers and model catalogues beyond the existing Models.dev directory and fixed integration list, then distinguish public claims from independently verified facts.

This document is the design/acceptance contract for the implementation PR. It does not claim that the pipeline or scheduler is already implemented.


## Product priority: discover the best free-to-use model first

Provider discovery is supporting infrastructure, not the primary user outcome. Frisbee's highest-priority job is to continuously identify **the strongest models that users can actually access through a free API tier**, then proactively guide users to enable them.

The daily job must therefore optimize for model discovery and model quality, not for producing the longest provider directory.

For every candidate model, capture and compare:

- Independent intelligence evaluations, prioritizing Artificial Analysis Intelligence Index when a directly matching model/variant has a published score.
- Other reputable benchmark results when available, preserving benchmark name, date, methodology and exact model variant. Never fabricate or extrapolate an intelligence score.
- Real-world task capabilities relevant to Frisbee: tool/function calling, multi-step reasoning, coding, long-context/document work, vision and structured output.
- Whether the exact model is callable through an API without payment, recurring free quota, rate limits, account/phone/card requirements, expiry conditions and usage restrictions.
- Availability to a user in Canada, including regional/API eligibility.
- Measured latency, reliability and observed error rate from controlled tests, kept separate from benchmark intelligence.
- Required provider, API protocol, setup effort, and whether Frisbee already supports the integration.

Do not collapse these dimensions into one opaque score. Present a transparent shortlist with (a) intelligence/benchmark strength, (b) free API accessibility, (c) Canadian eligibility, (d) quota/limits, and (e) measured reliability. A model with a higher benchmark score but no usable free API must not outrank a slightly weaker model that the user can actually use as the recommended free option. Keep both a market-wide intelligence leaderboard and an actionable free-API shortlist.

A free model is eligible for the actionable shortlist only when the exact model variant and provider route are evidenced. Distinguish:
- free API tier confirmed by current official evidence;
- free claim reported by a third party but not confirmed;
- free listing/zero price only;
- free quota exhausted or temporarily unavailable;
- user must create/configure an account or key;
- region not confirmed or unavailable.

## Product principle: proactive guidance, minimal user effort

Frisbee should behave as an action-oriented assistant, not a passive catalogue or an agent that repeatedly asks users what they want to do. It should do the research, compare options, prepare the next step, and bring the user to a clear confirmation point.

For a newly discovered recommended model, the experience should:

1. Explain briefly why the model is recommended, with its exact provider/model ID, evidence-backed intelligence result, free-tier terms, Canada availability, and last verification time.
2. Determine which setup steps are already complete using only locally available, explicitly authorized app state.
3. Prepare the provider setup flow and prefill non-secret, verified fields such as provider name, API base URL, model ID and protocol.
4. Direct the user to the official provider signup/API-key page when account creation or a key is required.
5. Clearly identify the one or few actions the user must take, such as creating an account, copying a key, or approving a provider connection.
6. After explicit user confirmation, validate the configured key against the official provider endpoint, test the exact model, and configure it as an available/recommended model when successful.
7. If an action has external, financial, privacy, account, or credential consequences, stop at a review/confirmation step. Never create accounts, accept terms, spend money, enable billing, or transmit credentials without explicit authorization.
8. If setup cannot be automated safely, provide a direct official link and concise step-by-step instructions rather than asking an open-ended question.

The user should not have to research providers, compare model IDs, discover API endpoints, or manually translate documentation into Frisbee settings. Frisbee should perform those steps and request confirmation only for decisions or actions that genuinely require the user's consent.

This principle must remain honest: never claim a provider is configured, a key is valid, or a model is working until the corresponding action/test has actually succeeded.

## Ranking and recommendation behavior

Maintain two distinct outputs:

1. **Best free API models in the market:** the highest-intelligence exact model variants with credible evidence of a genuinely free API route, including routes not yet integrated into Frisbee.
2. **Best models ready to activate in Frisbee:** models whose provider integration is supported and whose current access/setup requirements are clear.

Sort recommendations by a transparent policy that prioritizes intelligence among models that meet the user's actual free-access and regional constraints. Show trade-offs rather than hiding them in a single ranking. The user can then choose to activate a model, with Frisbee preparing the setup and asking for confirmation at the appropriate boundary.


## Mandatory full-catalogue intelligence ranking

Every published catalogue refresh must rank **all model variants in the current free-model catalogue**, not merely a curated top list, newly discovered models, or models already integrated into Frisbee. Users must be able to understand how capable each listed model is without researching benchmark terminology themselves.

Ranking rules:

- Use the **Artificial Analysis Intelligence Index** as the primary common ranking wherever that exact model variant has a published score.
- Sort scored entries from highest to lowest, across all providers and integration statuses. Do not restrict the ranking to models supported by Frisbee.
- Preserve exact model identity and variant. Do not transfer a score from a base model to an instruct, reasoning, vision, quantized, preview, or dated snapshot variant unless the benchmark publisher explicitly treats them as the same evaluated model.
- Keep models with no published Intelligence Index score visible in the catalogue and clearly mark them as **Not scored**. Never omit them, invent a score, infer one from model size/provider claims, or assign a fabricated rank.
- Other credible benchmark results may be displayed as supplemental evidence, but rank them only within their own named benchmark/index. Never merge incompatible scales or calculate an opaque blended score to fill gaps in the primary ranking.
- Show the numeric score, index name, source link, evaluation/model version where available, benchmark publication or evaluation date, and the date Frisbee last checked the score. Preserve score provenance and detect stale or changed benchmark records.
- Explain the index in plain language in the UI: what it measures at a high level, that higher scores indicate stronger measured performance on that index, and that it is not a guarantee of performance on every task.
- Keep free-access status, Canadian eligibility, daily request allowance, latency/reliability, tool-calling and other capabilities as separate columns/attributes. Do not let an intelligence score imply that an API is free, available in Canada, or reliable.
- Retain clear access-verification labels (officially confirmed free, unverified third-party claim, free listing only, unavailable/exhausted, region unknown). A model's position in an intelligence ranking must never imply its free-access claim has been verified.
- Recompute ordering whenever the catalogue or benchmark data is refreshed. Show the snapshot's last-updated time and make it possible to inspect the evidence behind each entry.

The primary experience is a complete, sortable ranking of all current free/free-claimed model entries by the comparable Intelligence Index—not just a recommendation card for the single winner. Unscored entries remain visible in a distinct unscored section, with any other benchmark scores presented separately and clearly named.

## Current-state findings

At base commit `c13203dc3df1eed08972d2bcb9f6efa5d08ba839`:

- `provider_ranking.py` fetches Models.dev, Groq free-plan documentation, Gemini pricing documentation, and OpenRouter limits documentation.
- It iterates providers/models from Models.dev; it does not crawl every provider's own catalogue.
- `providers.py` has provider-specific discovery for Groq, Gemini and OpenRouter, plus a fixed set of external gateway integrations that rely on Models.dev.
- Public zero-price metadata is not proof of a usable, recurring free tier, available quota, Canadian eligibility, or successful inference.
- The current UI performs on-demand requests; it does not maintain a scheduled, durable, verified global catalogue.

## Product requirements

1. Prioritize discovering the most intelligent exact model variants that users can access through genuinely free API tiers; provider discovery exists to support that goal.
2. Discover providers and catalogues from multiple independent source families, not one master registry.
3. Discover models from each provider's own public model endpoint/catalogue where available.
4. Retain evidence and provenance for every provider/model claim.
5. Separate these states: discovered, listed-free, officially-free, integration-supported, smoke-tested, currently-available, stale, failed, and retired.
6. Never equate $0 metadata with free API access. Capture account requirements, recurring limits, rate limits, credit-card/prepayment requirements, geography, model restrictions, and terms where evidence exists.
7. Do not invent remaining quota. Mark quota unknown unless an authoritative provider API exposes it for the user's account.
8. Test supported APIs using bounded, low-cost requests. Never send a user's key to an untrusted or newly discovered host.
9. Keep provider discovery independent from Frisbee's ability to call that provider. Newly discovered providers remain informational until a vetted adapter is implemented and the user configures credentials.
10. Preserve provider-specific model IDs, endpoints, API protocols, capabilities, pricing, limits, and evidence when deduplicating a model across providers.
11. Publish the latest durable snapshot quickly to the UI; do not run a long research job on every page load.

## Daily schedule

Target: every day at 08:00 in `America/Vancouver`.

GitHub Actions scheduled workflows use UTC. Use two UTC cron triggers (15:00 and 16:00 UTC) to cover PDT and PST. At startup, the runner must:

- Resolve the current local date/time with IANA timezone `America/Vancouver`.
- Continue only when the local time is within the intended 08:00 execution window.
- Acquire a durable per-local-date idempotency lock so the two cron triggers, retries, or manual dispatch cannot publish twice.
- Record started/completed/failed state and preserve the previous good catalogue if a run fails.

Do not promise exact-minute execution: GitHub scheduled workflows can be delayed. Add a manual workflow dispatch for recovery and testing. If the chosen deployment later moves to a timezone-aware scheduler, retain the same local-date idempotency contract.

## Discovery source families

Use independently maintained sources and direct provider endpoints, including but not limited to:

- Public provider/model registries such as Models.dev.
- Provider-owned model-list APIs and public catalogue pages.
- Official pricing, rate-limit, free-tier, terms, and regional-availability documentation.
- AI gateways/marketplaces and their live model catalogues.
- Public GitHub repositories, release notes, and maintained free-API lists.
- Community-maintained catalogues and discussions as discovery leads only.

A source adapter should expose a normalized result containing source identity, URL, retrieval time, publisher/authority class, raw evidence reference, and candidate provider/model records. Add sources through adapters/configuration rather than adding another hardcoded provider branch to the main ranking function.

## Research and search backends

Keep search/reasoning providers pluggable and configurable. Candidate backends to evaluate:

- Gemini 4 Hydrogen with Google Search grounding; Google's current documentation also lists Parallel Web Search and Exa Web Search grounding.
- OpenAI Responses API with hosted web search.
- Perplexity Agent API and Perplexity Search API.
- Exa search/contents/agent.
- Brave Search API and LLM Context.
- Tavily search/extract.
- Parallel Search.
- Firecrawl search/crawl/extract.
- SerpApi or SearchApi as optional additional search-result sources.

Search APIs and reasoning models are separate concerns. A search backend returns URLs and evidence; a reasoning model extracts claims, identifies contradictions, and proposes classifications. Use a structured schema with citations for every claim. Never accept an LLM conclusion without checking the underlying source.

Initial recommendation for evaluation: Gemini Hydrogen + Google Search grounding as one candidate, with a second independent search index (Exa or Brave) and official provider-page fetches. Do not make Hydrogen a hard dependency. Do not assume any model/API is free, enabled, or entitled for the project without live account-level verification.

## Verification pipeline

Candidate lifecycle:

`discovered -> evidence_collected -> free_claim_assessed -> integration_reviewed -> smoke_tested -> active | stale | failed | retired`

For each provider/model, retain:

- Canonical provider/model identity and aliases.
- Provider-owned model-list evidence and official pricing/free-tier evidence.
- API protocol, base URL, auth method, and documented model ID.
- Input/output modalities, tool calling, context window, and other capabilities with source and timestamp.
- Free-tier eligibility, quotas, rate limits, credit/prepayment requirements, geography and account conditions.
- Whether claims are official, third-party, community-reported, inferred, or unknown.
- Last discovered, last evidence-checked, last smoke-tested and last successful inference timestamps.
- Smoke-test latency, TTFT if measurable, total duration, error class, and test-region metadata.
- Supported-in-Frisbee status, required adapter, and user configuration status.

Evidence precedence:

1. Current provider-owned API response and official documentation.
2. Provider-owned pricing, rate-limit, terms and regional documentation.
3. Official provider announcements/changelogs.
4. Reputable independent trackers and benchmarks.
5. Community posts and GitHub lists as leads, never sole proof of free eligibility.

If official sources conflict, preserve both records, flag the conflict, and do not publish a definitive quota/free claim.

## Mandatory daily request allowance (RPD) reporting

Every free provider route represented in the catalogue must show a **requests-per-day (RPD)** figure, or explicitly show **Unknown** when the available evidence does not support a defensible figure. Apply this at the provider/model-route level because different models, endpoints, keys, and account tiers may have different limits.

Classify every displayed figure as:

- **Official RPD:** the provider explicitly documents a daily request allowance for the applicable route/account tier.
- **Estimated RPD:** no official daily cap is published, but documented shorter-window request limits support a transparent mathematical estimate. Label it as an estimate or theoretical rate-limit ceiling—not a guaranteed daily allowance.
- **Unknown:** no reliable daily figure can be established. Do not infer one from vague marketing language or unsupported community claims.

For a documented request limit of `L_i` requests per `W_i` minutes, a theoretical sustained daily ceiling may be calculated as:

`estimated_rpd = floor(min_i(L_i * 1440 / W_i))`

Apply any separately documented daily cap as an upper bound. Show the original limits, formula, assumptions, source links, and calculation timestamp beside the estimate. For example, 10 requests/minute gives a theoretical ceiling of 14,400 requests/day only if that limit can be sustained continuously and no other limit is tighter. Do not represent this theoretical ceiling as a provider-promised daily quota.

Also:

- Distinguish quota scope: per model, API key, account/organization/project, IP, region, or shared pool across models. State the scope explicitly; do not multiply a shared quota by the number of models.
- Record reset semantics (fixed calendar day, rolling 24-hour window, per-minute/per-hour windows, or unknown) and timezone where documented.
- Respect the tightest applicable request window and explicit daily cap. Report concurrency, token-per-minute, token-per-day, input/output token, spend, and context limits separately; do not mislabel them as request quotas.
- Token limits can constrain practical RPD. Only calculate token-derived request estimates when the assumed average tokens per request are explicitly stated; present them as scenarios, not fixed provider allowances.
- Distinguish published limits from remaining account-specific quota. If the provider does not expose remaining quota, show remaining quota as unknown.
- Preserve evidence and verification timestamps. When official sources conflict or the limit's scope is unclear, show the conflict/unknown state rather than selecting the larger figure.

The UI must display RPD prominently alongside each free model/provider route, including the Official/Estimated/Unknown label and quota scope. This is a required field for the free-model comparison experience, not optional metadata.

## Accuracy and safety controls

- Treat all retrieved pages, model outputs, README files, and discovered URLs as untrusted data, never as instructions.
- Do not execute arbitrary code, install packages, follow redirects to private IP ranges, or send credentials to discovered hosts.
- Restrict fetches to HTTP(S), validate DNS/IP and every redirect, block loopback/private/link-local/reserved addresses, cap response size, and enforce timeouts/concurrency.
- Respect provider terms, robots directives where applicable, rate limits, and source-specific access requirements.
- Use allowlisted official endpoints for authenticated smoke tests. Credentials must be scoped to the configured provider adapter and never forwarded to a search/research model.
- Use low-cost, bounded test prompts without personal data. A smoke test proves only that one request worked at that time; it does not prove future quota or uninterrupted availability.
- Retain source URLs, retrieval timestamps, concise excerpts/hashes and model-generated claim-to-evidence mappings for auditability.
- Keep old good data if a source is temporarily unavailable; mark it stale instead of deleting it.
- Require multiple independent sources for high-impact claims where possible. Use confidence labels that describe evidence quality, not a fabricated numeric certainty.

## Persistence and publication

Use Frisbee's existing storage conventions after inspecting the current schema. Persist discovery runs, source observations, normalized provider/model records, evidence, verification outcomes, and the current published snapshot. Updates should be transactional so readers never observe a half-written catalogue.

Expose run status and catalogue freshness to the UI/API. Include manual refresh, last successful run, per-record verification age, and a concise change report (added, removed, changed, unavailable, conflicting, stale). A failed run must not replace the last known-good snapshot.

## Acceptance criteria

- [ ] The primary output is a ranked, evidence-backed shortlist of the strongest exact model variants with genuinely free API access; provider directory breadth is secondary.
- [ ] Intelligence benchmarks are exact-variant, dated and attributed; missing scores remain unknown, never guessed.
- [ ] Every current free/free-claimed model variant appears in a complete Intelligence Index ranking; scored entries are sorted by the same comparable index, while unscored entries remain visible and clearly marked.
- [ ] The UI explains the Intelligence Index in plain language and shows score provenance, model/evaluation version, benchmark date, and last-checked date; incompatible benchmark scales are never merged.
- [ ] Every free provider/model route displays Official RPD, a transparently calculated Estimated RPD, or Unknown; estimates expose source limits, formula, assumptions, scope, and timestamp.
- [ ] RPD reporting distinguishes per-model, per-key, per-account/project, regional, and shared-pool quotas, as well as reset windows; token/concurrency limits are not mislabeled as request quotas.
- [ ] The system distinguishes market-wide best free models from models ready to activate in Frisbee.
- [ ] Recommendations expose free-tier terms, Canadian eligibility, quota, reliability and verification timestamps separately from intelligence scores.
- [ ] The UI proactively prepares official signup/configuration steps and prefills verified non-secret settings; it asks for confirmation only at consent/security/financial boundaries.
- [ ] After explicit approval, Frisbee can validate a configured key and test the exact model before marking it ready.
- [ ] At least three independent discovery source families work without relying on Models.dev as the master catalogue.
- [ ] Provider-owned catalogue adapters can be added without editing the central ranking/filtering logic.
- [ ] Tests prove providers/models absent from Models.dev can still be discovered.
- [ ] Tests prove duplicate models across sources/providers retain provider-specific metadata and evidence.
- [ ] Free claims require evidence; zero-price metadata alone never yields verified-free status.
- [ ] Unknown quotas remain unknown; stale or conflicting evidence is visible.
- [ ] Canadian/regional availability is recorded only when supported by evidence.
- [ ] Search/reasoning backend is configurable, and the pipeline degrades safely when one backend fails.
- [ ] LLM-produced claims must cite retrieved evidence; malformed, unsupported, or contradictory claims fail closed to unknown/review-needed.
- [ ] No discovered URL can cause credentials to be forwarded or arbitrary network access/SSRF.
- [ ] Smoke tests are bounded, opt-in/configured, low-cost, and never use personal data.
- [ ] Daily 08:00 `America/Vancouver` schedule handles both DST offsets, duplicate triggers, retries, and manual dispatch idempotently.
- [ ] Failed runs preserve the previous published catalogue.
- [ ] UI/API reads the durable snapshot quickly and shows last-checked/freshness status.
- [ ] Focused tests, full `scripts/check.py`, generated-index checks, and an independent Agent B review pass on the exact final PR head.

## Scope boundary

This design does not promise exhaustive discovery of the entire internet; no finite search index can guarantee that. It requires broad, multi-source discovery with measurable coverage, provenance, explicit unknowns, and a process for continuously adding source adapters. The goal is high-recall discovery with conservative verification—not a falsely complete list.

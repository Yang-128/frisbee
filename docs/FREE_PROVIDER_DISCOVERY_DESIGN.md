# Daily Free-Provider Discovery and Verification

## Objective

Replace the current narrow, registry-led free-provider catalogue with a source-agnostic discovery and verification pipeline. The system must discover providers and model catalogues beyond the existing Models.dev directory and fixed integration list, then distinguish public claims from independently verified facts.

This document is the design/acceptance contract for the implementation PR. It does not claim that the pipeline or scheduler is already implemented.

## Current-state findings

At base commit `c13203dc3df1eed08972d2bcb9f6efa5d08ba839`:

- `provider_ranking.py` fetches Models.dev, Groq free-plan documentation, Gemini pricing documentation, and OpenRouter limits documentation.
- It iterates providers/models from Models.dev; it does not crawl every provider's own catalogue.
- `providers.py` has provider-specific discovery for Groq, Gemini and OpenRouter, plus a fixed set of external gateway integrations that rely on Models.dev.
- Public zero-price metadata is not proof of a usable, recurring free tier, available quota, Canadian eligibility, or successful inference.
- The current UI performs on-demand requests; it does not maintain a scheduled, durable, verified global catalogue.

## Product requirements

1. Discover providers and catalogues from multiple independent source families, not one master registry.
2. Discover models from each provider's own public model endpoint/catalogue where available.
3. Retain evidence and provenance for every provider/model claim.
4. Separate these states: discovered, listed-free, officially-free, integration-supported, smoke-tested, currently-available, stale, failed, and retired.
5. Never equate $0 metadata with free API access. Capture account requirements, recurring limits, rate limits, credit-card/prepayment requirements, geography, model restrictions, and terms where evidence exists.
6. Do not invent remaining quota. Mark quota unknown unless an authoritative provider API exposes it for the user's account.
7. Test supported APIs using bounded, low-cost requests. Never send a user's key to an untrusted or newly discovered host.
8. Keep provider discovery independent from Frisbee's ability to call that provider. Newly discovered providers remain informational until a vetted adapter is implemented and the user configures credentials.
9. Preserve provider-specific model IDs, endpoints, API protocols, capabilities, pricing, limits, and evidence when deduplicating a model across providers.
10. Publish the latest durable snapshot quickly to the UI; do not run a long research job on every page load.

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

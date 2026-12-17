# Frisbee

**Your AI. Your way. Your freedom.**

*AI is the frisbee. The game is YOURS to create.*

## Why Frisbee exists

We are living through a remarkable shift. Knowledge, creative tools, computing power, and artificial intelligence that once felt distant or inaccessible are becoming available to more people. A growing ecosystem of AI models, APIs, tools, and free services gives individuals possibilities that were difficult to imagine just a few years ago.

But access is only the beginning. These resources are scattered across providers, accounts, interfaces, API keys, pricing models, and usage limits. People should not have to surrender their choices to one platform—or become experts in every provider's ecosystem—just to make useful things with AI.

**Frisbee exists to make those possibilities easier to reach, bring together, and make personal.**

Picture a frisbee flying beneath a wide, endless blue sky. There is no single official way to play. You decide how to throw it, who to play with, what rules to invent, and what kind of game to create. The frisbee makes the game possible; it does not dictate what the game must be.

That is how we think about AI.

AI can help people explore, learn, build, and accomplish things that once seemed out of reach. But AI is a tool—not the source of our purpose, imagination, or judgment. **Human creativity is still the most precious part.** The point is not to let AI decide what to make. The point is to give more people the resources and freedom to make what matters to them.

## What Frisbee is

**Frisbee is a free, open-source personal AI workspace that brings multiple AI providers and useful tools together, so you can shape an assistant around your own needs.**

Connect supported AI providers with your own API keys. Explore free models and free access options where available. Use different models, tools, context, and workflows in one personal application. Make choices based on what you need—not on one provider's idea of how everyone should use AI.

Frisbee is built around five ideas:

- **Freedom:** Bring your own API keys and connect supported providers instead of being locked into one model or ecosystem.
- **Access:** Discover free models and free-tier options across providers, and compare the practical capabilities and limits that matter.
- **Personalization:** Shape the assistant around your own preferences, conversations, tools, context, and everyday tasks. Your needs should guide the experience.
- **Openness:** The application is free and open source. You can inspect how it works, adapt it, contribute improvements, and make it your own.
- **Creativity:** There should not be one prescribed way to use AI. Frisbee aims to give people the freedom to experiment, develop their own workflows, and create something genuinely useful in their lives.

Frisbee itself is free to use. The AI services it connects to are operated by third parties: their API keys, account requirements, pricing, quotas, and terms still apply. Some models and services have free options; others may charge. Frisbee does not turn paid provider usage into free usage or remove provider-imposed limits.

**We do not want everyone to play the same game. We want to make it easier for everyone to create their own.**

## How Frisbee works

Frisbee brings several parts of the AI ecosystem into one personal workspace:

1. **Connect your providers.** Configure API credentials for supported AI providers and access their available models from one application.
2. **Explore your options.** Discover listed free models, compare provider capabilities and usage limits, and check the provider's own terms before relying on a free allowance.
3. **Choose how to work.** Select models, configure tools, and use the capabilities that fit the task. The application provides a best-available option within the selected connected provider, while keeping manual model selection available.
4. **Give your assistant context.** Continue conversations, work with local documents and images, and optionally use project-scoped memory.
5. **Put AI to work.** Use supported tools and integrations to work with information and services beyond a chat response, with approval controls for consequential actions.
6. **Make it yours.** Adjust the providers, models, tools, context, and workflows that make the application useful in your own life.

The goal is not to make people dependent on one AI product. It is to help people use the wider ecosystem of AI resources with more choice and control.

## Current capabilities

The vision is broader than any single release. The current application provides these foundations:

- Streaming AI chat with bounded intent assessment and purposeful clarification.
- Multiple AI providers and models, including free-model discovery and provider usage comparisons.
- A provider-independent model picker: each model is labelled with its provider, while Auto selects a lightweight free model for everyday requests and a stronger configured free model for complex work.
- MCP tool discovery, per-tool controls, and tool execution.
- Web search and integrations with Google Calendar, Google Tasks, and Gmail.
- Approval workflows for consequential Calendar changes and Gmail sending.
- Durable execution tracking with visible progress, tool activity, approval pauses, failures, and recovery status.
- Opt-in, project-scoped workplace memory with restricted retrieval boundaries.
- Local file and document browsing, image attachments, and vision-capable model support.
- Built-in decimal calculations, grouped totals, and common unit conversions.
- Conversation history, SQLite persistence, usage tracking, and optional Tauri desktop packaging.
- Provider credentials configured through the local environment or, on macOS, optionally remembered in Keychain.

**Automatic model routing:** Auto mode currently routes only across configured Groq, Gemini, and OpenRouter free-model catalogues. A low-cost complexity heuristic chooses a lightweight model for routine requests and a stronger model for multi-step work; an exact DeepSeek 1214 variant is preferred only when it is present in a configured free catalogue. Manual model selection remains available. The complete daily multi-source Intelligence Index snapshot and scheduled detector are specified separately in [PR #171](https://github.com/Yang-128/frisbee/pull/171); unavailable benchmark scores and quotas remain explicitly unknown.

Frisbee is designed primarily for everyday AI users—not as another developer-focused coding agent or vibe-coding platform. It aims to make powerful tools more approachable without requiring people to become prompt-engineering experts. Experimental coding functionality is separate from the primary product direction.

## Current application

Frisbee is a Python/FastAPI AI assistant with a browser frontend, model-first selection and provider-aware routing, MCP tools, Google integrations, conversation history, usage tracking, and an optional Tauri desktop application.

The backend and conversation database run locally on macOS. "Local-first" describes the application runtime and local data storage; it does not mean model inference is performed entirely on-device. When you use an external provider or connected service, the relevant request content is sent to that provider or service under its terms.

## Requirements

- macOS
- Python 3.11 or newer (project virtual environment; Python 3.12 recommended)
- Node.js and npm for Tauri tooling
- Rust toolchain for desktop builds
- API credentials for whichever AI providers and integrations you use

## Web development setup

Create and activate a virtual environment, then install dependencies:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt

Configure provider credentials in the runtime environment file. See the .env.example file for supported variable names. Never commit credentials.

Start the web application:

    ./scripts/start-web.sh

The development server uses 127.0.0.1:8000.

## Features

- Streaming AI chat with bounded intent assessment and purposeful clarification.
- Multiple AI providers and models, including free-model discovery and provider usage comparisons.
- MCP tool discovery, per-tool controls, and tool execution.
- Google Calendar, Google Tasks, and Gmail integrations.
- Approval workflows for Calendar changes and Gmail sending.
- Durable execution tracking with progress, tool events, approval pauses, failures, and recovery status.
- Opt-in project-scoped workplace memory.
- Local file and document browsing, image attachments, and vision-capable model support.
- Built-in decimal calculations, grouped totals, and common unit conversions.
- Conversation history, SQLite persistence, and usage tracking.
- Optional Tauri desktop packaging.

Conversation titles are short summaries of each chat and update as the discussion develops. Empty drafts are not saved, so refreshing the page does not create blank history entries. Scroll **Recent** to reopen a conversation; on a phone, use **History**.

See [the feature guide](docs/FEATURE_GUIDE.md) for implementation locations.

## Image attachments and vision support

### Application upload limits

Per chat message:

- Maximum 4 images.
- Maximum 6 MB per image.
- Maximum 16 MB combined.
- Supported formats: PNG, JPEG, and WEBP.
- Images are stored with the conversation in SQLite.

There is no application-enforced daily image-upload limit. Providers may impose separate quotas, token limits, image-size limits, and model-specific restrictions.

### Vision behavior

Images are sent directly to the selected model as data URLs in an OpenAI-compatible multimodal message format.

Vision-capable models can interpret image contents alongside the user's text. Text-only models cannot interpret images; the application checks model capability and rejects unsupported image requests.

There is no automatic image-to-text fallback. The application does not first send images to a separate vision service to generate descriptions for a text-only model.

## Files, tools, and free models

**Files** opens the app's local documents folder. Select a folder to browse it or a file to preview it. Use **Attach text to chat** to send extracted text from one document with your next message. The selected model provider receives that text. Use **Download original** to open the actual file in an app, including formats that do not have a text preview.

**Tools** groups related actions together. Expand a group to enable or disable it, or expand an individual operation to inspect its parameters and try it. The chat picker uses the same groups and respects disabled operations.

The built-in **Calculations** tool supports decimal sums, averages, division, percentages, grouped totals, and conversions between supported length, mass, and time units. It uses Python's Decimal arithmetic with a 28-digit precision context rather than binary floating-point arithmetic.

The provider picker’s **Find new provider…** checks the Models.dev directory for explicitly free text-chat models with zero listed input and output prices. Built-in providers can be selected directly. External listings link to the provider and require checking their terms.

Kilo Gateway and OpenCode can be added from their discovery cards. Choose **Add provider** for the official setup link and the key variable to set in the server's .env file. Restart the app after saving the key. The provider then appears in the chat picker and loads models listed as free in the directory. Confirm free eligibility with the provider before using it.

Each provider card names a representative free model, its practical strengths, and its usage limits. The finder chooses the best model-and-quota combination for each provider. Tool calling, reasoning, image input and long context make up 60% of the ranking; daily allowance makes up 40%, with diminishing returns up to 1,000 requests per day. Where a token cap also applies, the estimate assumes 2,000 tokens per request and uses the tighter limit. Gemini figures are app reference values; check the linked provider page for your account. Providers without a comparable daily cap appear separately, ordered by capabilities.

**Check for free models…** checks the selected provider: Groq’s Free Plan limits, Google’s Gemini free-tier pricing, or OpenRouter’s zero-price chat catalog. For connected Groq and Gemini accounts, results must also appear in the account’s model list. Free-tier eligibility depends on the account plan. Manual model choices outside the verified free list are labeled **check pricing**.

**Default (best available)** automatically resolves to the highest-ranked free model on the selected connected provider. The practical ranking favors tool calling, image input, provider-specific model preferences, then context length up to 131,072 tokens and recency where available. Manual selection overrides the default for the session.

Open **Connect an API key** for official provider links and the matching environment variable. The in-app connection form keeps a key temporary by default; on macOS, select **Remember this API key in macOS Keychain** to persist it. Alternatively, save the key in the server's local .env file and restart the app. Packaged installations use the app's data directory for this file.

## Experimental GitHub issue coding (local development only)

See [the coding mode guide](docs/CODING_MODE.md). The first version uses the configured Gemini 3.5 Flash-Lite account to retrieve an open issue, inspect and edit a committed source snapshot in a local isolated Docker worker, run checks and produce a reviewable patch. It is opt-in and does not apply patches, commit, push, or restart the live application. Docker setup and an explicitly authorized local coding session are required.

## Testing

Install the pinned test requirements (which include the runtime requirements and the independent CommonMark parser used as a test oracle), then run the checks with Node.js 22 on your PATH.

    .venv/bin/python -m pip install -r requirements-test.txt
    .venv/bin/python scripts/check.py

GitHub Actions runs the same command on pushes and pull requests. It checks Python and browser JavaScript syntax and runs the unit tests in tests/ with a temporary application data directory. Add new unit tests in files named test_*.py. An empty suite fails the check.

For a live MCP integration smoke test, use the project environment to discover tools and call the current-time tool.

    .venv/bin/python test_mcp.py

## Developer documentation

- [Documentation index](docs/README.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Repository map](docs/REPOSITORY_MAP.md)
- [Function index](docs/FUNCTION_INDEX.md)
- [Feature code map](docs/FEATURE_CODE_MAP.md) — generated cross-layer implementation references.
- [Dependency map](docs/DEPENDENCY_MAP.md)
- [Data flow](docs/DATA_FLOW.md)
- [Feature guide](docs/FEATURE_GUIDE.md)
- [Cleanup audit](docs/CLEANUP_AUDIT.md)
- [Development log](docs/DEVELOPMENT_LOG.md)

Regenerate the repository indexes after source changes:

    .venv/bin/python scripts/generate_code_map.py

Never commit .env, OAuth tokens, local databases, pending-action files, or personal data.

## Contributing

See [Contributing](CONTRIBUTING.md) for issue reports, branches, checks, and pull requests.

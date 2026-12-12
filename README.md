# My AI Agent

**AI doesn't always need to be smarter. Sometimes, it just needs to understand you better.**

People ask AI to correct an essay, explain a lesson, write an email, or plan their day. They often receive an answer that sounds reasonable but misses what they actually wanted. The problem is not always the model's intelligence. It is often a mismatch between what the person means and what the model has been told to do.

Most people should not have to learn prompt engineering, know which model to choose, or understand how to connect tools just to get useful help from AI.

**My AI Agent is built around a simple idea: understand the person before deciding how AI should respond or act.**

It treats a conversation as the beginning of a task, not just a prompt to forward. The agent should identify the intended outcome, relevant context, preferences, and constraints. When an important detail is missing, it should ask a focused question instead of guessing. It can then turn the clarified request into clear instructions and use suitable AI models and tools to help accomplish the task.

For example, "Can you correct my essay?" could mean fixing grammar while preserving the student's own voice, rewriting the essay, or giving feedback against an assignment rubric. Those are different jobs. The agent should establish which outcome the person wants before choosing how to handle the request.

## How it should work

1. **Understand the goal.** Identify what the person is trying to accomplish, not just the literal words they typed.
2. **Clarify only what matters.** Detect missing details that could materially change the outcome and ask the smallest number of useful questions. Do not turn simple requests into interviews.
3. **Define the task.** Convert the person's goal, answers, context, preferences, and constraints into a clear task the model can handle.
4. **Choose an approach.** Use suitable model capabilities and tools, taking availability and cost into account. The longer-term direction is to make this choice increasingly automatic rather than making users manage providers and models themselves.
5. **Act with appropriate control.** Use connected tools to do useful work, while requesting approval before consequential external actions.
6. **Show the outcome.** Make progress, tool activity, approvals, errors, and completion understandable so the user knows what happened.

## What makes My AI Agent different

- **Intent-first, not prompt-first.** The user describes what they want in ordinary language; the agent takes responsibility for understanding the request and preparing useful model instructions.
- **Purposeful clarification, not constant questioning.** The agent asks when an answer would change the work, and proceeds directly when the request is already clear.
- **Flexible AI providers, not one-model dependence.** The application supports models from multiple providers and helps users discover free options and compare practical capabilities and usage limits.
- **Task assistance, not just text generation.** MCP tools, local files, web search, and Google integrations let the assistant work with services and information beyond the chat response.
- **User control, not hidden automation.** Tool availability can be managed, consequential Google actions use approval workflows, and execution status is visible.
- **Context with boundaries.** Opt-in project-scoped memory can provide relevant continuity without treating every conversation as project context.

The goal is not to make people better at talking to AI. **The goal is to make AI better at understanding people and helping them get things done.**

My AI Agent is designed primarily for everyday AI users—not as another developer-focused coding agent or vibe-coding platform. It aims to make tools such as ChatGPT and Gemini easier to use without requiring people to become prompt-engineering experts. Experimental coding functionality is separate from this primary product direction.

## Product direction and current capabilities

The complete experience described above is the product direction; not every part is fully automated today. The current application already provides the foundations:

- Bounded intent assessment that can ask one material clarification question or recognize a direct answer to a pending clarification.
- Manual provider and model selection, provider discovery, free-model discovery, and best-available free-model selection within the connected provider.
- MCP tool discovery and execution, with controls for enabling and disabling tools.
- Google Calendar, Google Tasks, and Gmail integrations, with approval workflows for consequential operations.
- Durable execution records and visible progress, tool activity, approval pauses, failures, and recovery status.
- Opt-in, project-scoped workplace memory with restricted retrieval boundaries.
- Local conversation persistence, document browsing, image attachments, usage tracking, and optional Tauri desktop packaging.

**What remains a longer-term goal:** automatically routing tasks across all connected providers, selecting models without requiring the user to manage provider choices, and broader autonomous task planning. The current model picker and best-available option should not be mistaken for fully automatic cross-provider orchestration.

## Current application

My AI Agent is a Python/FastAPI AI assistant with a browser frontend, provider selection, MCP tools, Google integrations, conversation history, usage tracking, and an optional Tauri desktop application.

The backend and conversation database run locally on macOS. "Local-first" describes the application runtime and local data storage; it does not mean model inference is performed entirely on-device. When you use an external provider or connected service, the relevant request content is sent to that provider or service under its terms.

## Requirements

- macOS
- Python 3.12 (project virtual environment)
- Node.js and npm for Tauri tooling
- Rust toolchain for desktop builds
- API credentials for whichever AI providers and integrations you use

## Web development setup

Create and activate a virtual environment, then install dependencies:

    python3 -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt

Configure provider credentials in the runtime environment file. See `.env.example` for supported variable names. Never commit credentials.

Start the web application:

    ./scripts/start-web.sh

The development server uses `127.0.0.1:8000`.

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

## Image Attachments and Vision Support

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

**Files** opens My AI Agent Documents. Select a folder to browse it or a file to preview it. Use **Attach text to chat** to send extracted text from one document with your next message. The selected model provider receives that text. Use **Download original** to open the actual file in an app, including formats that do not have a text preview. **Tools** groups related actions together. Expand a group to enable or disable it, or expand an individual operation to inspect its parameters and try it. The chat picker uses the same groups and respects disabled operations.

The built-in **Calculations** tool supports decimal sums, averages, division, percentages, grouped totals, and conversions between supported length, mass, and time units. It uses Python's `Decimal` arithmetic with a 28-digit precision context rather than binary floating-point arithmetic.

The provider picker’s **Find new provider…** checks the Models.dev directory for explicitly free text-chat models with zero listed input and output prices. Built-in providers can be selected directly. External listings link to the provider and require checking their terms.

Kilo Gateway and OpenCode can be added from their discovery cards. Choose **Add provider** for the official setup link and the key variable to set in the server’s `.env`. Restart the app after saving the key. The provider then appears in the chat picker and loads models listed as free in the directory. Confirm free eligibility with the provider before using it.

Each provider card names a representative free model, its practical strengths, and its usage limits. The finder chooses the best model-and-quota combination for each provider. Tool calling, reasoning, image input and long context make up 60% of the ranking; daily allowance makes up 40%, with diminishing returns up to 1,000 requests per day. Where a token cap also applies, the estimate assumes 2,000 tokens per request and uses the tighter limit. Gemini figures are app reference values; check the linked provider page for your account. Providers without a comparable daily cap appear separately, ordered by capabilities.

**Check for free models…** checks the selected provider: Groq’s Free Plan limits, Google’s Gemini free-tier pricing, or OpenRouter’s zero-price chat catalog. For connected Groq and Gemini accounts, results must also appear in the account’s model list. Free-tier eligibility depends on the account plan. Manual model choices outside the verified free list are labeled **check pricing**.

**Default (best available)** automatically resolves to the highest-ranked free model on the selected connected provider. The practical ranking favors tool calling, image input, provider-specific model preferences, then context length up to 131,072 tokens and recency where available. Manual selection overrides the default for the session.

Open **Connect an API key** for official provider links and the matching environment variable. The in-app connection form keeps a key temporary by default; on macOS, select **Remember this API key in macOS Keychain** to persist it. Alternatively, save the key in the server’s local `.env` file and restart the app. Packaged installations use the app’s data directory for this file.

## Experimental GitHub issue coding (local development only)

See [the coding mode guide](docs/CODING_MODE.md). The first version uses the configured Gemini 3.5 Flash-Lite account to retrieve an open issue, inspect and edit a committed source snapshot in a local isolated Docker worker, run checks and produce a reviewable patch. It is opt-in and does not apply patches, commit, push, or restart the live application. Docker setup and an explicitly authorized local coding session are required.

## Testing

Install the pinned test requirements (which include the runtime requirements and the independent CommonMark parser used as a test oracle), then run the checks with Node.js 22 on your PATH.

    .venv/bin/python -m pip install -r requirements-test.txt
    .venv/bin/python scripts/check.py

GitHub Actions runs the same command on pushes and pull requests. It checks Python and browser JavaScript syntax and runs the unit tests in `tests/` with a temporary application data directory. Add new unit tests in files named `test_*.py`. An empty suite fails the check.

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

Never commit `.env`, OAuth tokens, local databases, pending-action files, or personal data.

## Contributing

See [Contributing](CONTRIBUTING.md) for issue reports, branches, checks, and pull requests.

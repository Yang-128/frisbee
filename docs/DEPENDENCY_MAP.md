# Dependency Map

> Generated from source imports and declared dependency manifests. Static inventory only; it does not represent runtime call relationships.

## Local Python module imports

### `agent.py`

- No imports of other local Python modules detected.

### `app.py`

- `apps`
- `calendar_approval`
- `chat`
- `coding_routes`
- `custom_api_connections`
- `gmail_approval`
- `google_integrations`
- `preferences`
- `provider_configuration`
- `provider_credentials`
- `provider_keychain`
- `provider_ranking`
- `providers`
- `runtime`
- `storage`
- `task_approval`
- `tools`
- `workflows`

### `apps.py`

- No imports of other local Python modules detected.

### `backend_launcher.py`

- `app`
- `mcp_server`

### `calculations.py`

- No imports of other local Python modules detected.

### `calendar_approval.py`

- `runtime`

### `chat.py`

- `app`
- `apps`
- `calendar_approval`
- `gmail_approval`
- `gmail_digest`
- `intent_assessment`
- `preferences`
- `providers`
- `school_timetable`
- `storage`
- `task_approval`
- `tool_loading`
- `tools`
- `workflows`

### `coding_agent.py`

- `coding_checkpoints`
- `gemini_hydrogen_free`
- `github_coding`
- `providers`
- `storage`
- `terminal_runner`

### `coding_app.py`

- `coding_routes`
- `runtime`

### `coding_chain.py`

- `coding_agent`
- `coding_checkpoints`
- `coding_cursor`
- `external_development`
- `gemini_hydrogen_free`
- `github_coding`
- `providers`
- `storage`
- `terminal_runner`
- `workplace_memory`

### `coding_checkpoints.py`

- `terminal_runner`

### `coding_cursor.py`

- No imports of other local Python modules detected.

### `coding_routes.py`

- `coding_agent`
- `coding_chain`
- `coding_checkpoints`
- `external_development`
- `gemini_hydrogen_free`
- `github_coding`
- `providers`
- `runtime`
- `terminal_runner`
- `workplace_memory`

### `coding_sandbox/policy.py`

- No imports of other local Python modules detected.

### `coding_sandbox/worker.py`

- `policy`

### `custom_api_connections.py`

- `runtime`

### `custom_api_transport.py`

- No imports of other local Python modules detected.

### `external_development.py`

- `coding_agent`
- `coding_checkpoints`
- `terminal_runner`

### `gemini_hydrogen_free.py`

- `coding_cursor`
- `storage`
- `workplace_memory`

### `github_coding.py`

- `coding_checkpoints`
- `provider_keychain`
- `terminal_runner`

### `gmail_approval.py`

- `runtime`

### `gmail_digest.py`

- No imports of other local Python modules detected.

### `google_integrations.py`

- `runtime`

### `intent_assessment.py`

- No imports of other local Python modules detected.

### `mcp_client.py`

- `runtime`

### `mcp_server.py`

- `calculations`
- `google_integrations`
- `storage`
- `web_search`

### `preferences.py`

- `storage`

### `provider_configuration.py`

- `preferences`
- `runtime`
- `storage`
- `workflows`

### `provider_credentials.py`

- `custom_api_connections`
- `custom_api_transport`

### `provider_keychain.py`

- `runtime`

### `provider_ranking.py`

- `providers`
- `storage`

### `providers.py`

- `custom_api_connections`
- `custom_api_transport`
- `provider_configuration`
- `provider_keychain`
- `runtime`

### `runtime.py`

- No imports of other local Python modules detected.

### `school_timetable.py`

- No imports of other local Python modules detected.

### `scripts/build_coding_image.py`

- No imports of other local Python modules detected.

### `scripts/check.py`

- No imports of other local Python modules detected.

### `scripts/compile_coding_worker_lock.py`

- No imports of other local Python modules detected.

### `scripts/generate_code_map.py`

- No imports of other local Python modules detected.

### `scripts/smoke_coding_sandbox.py`

- `terminal_runner`

### `scripts/verify_coding_image_inputs.py`

- No imports of other local Python modules detected.

### `scripts/verify_coding_worker_lock.py`

- No imports of other local Python modules detected.

### `storage.py`

- `gemini_hydrogen_free`
- `runtime`

### `task_approval.py`

- `google_integrations`
- `runtime`

### `terminal_runner.py`

- No imports of other local Python modules detected.

### `test_mcp.py`

- `mcp_client`

### `tests/pgp_adversarial_cases.py`

- No imports of other local Python modules detected.

### `tests/test_apps.py`

- `app`
- `apps`
- `tools`

### `tests/test_calculations.py`

- `calculations`
- `mcp_client`
- `tool_loading`

### `tests/test_calendar_approval.py`

- `calendar_approval`

### `tests/test_capabilities.py`

- `app`
- `provider_ranking`
- `providers`
- `storage`

### `tests/test_chat_intent_assessment.py`

- `chat`
- `providers`
- `storage`
- `workplace_memory`

### `tests/test_chat_paid_model_boundary.py`

- `chat`

### `tests/test_coding_agent.py`

- `coding_agent`
- `terminal_runner`

### `tests/test_coding_chain.py`

- `coding_agent`
- `coding_chain`
- `coding_checkpoints`
- `pgp_adversarial_cases`
- `terminal_runner`

### `tests/test_coding_external.py`

- `coding_checkpoints`
- `external_development`
- `terminal_runner`

### `tests/test_coding_hydrogen_selection.py`

- `coding_chain`
- `coding_routes`
- `external_development`
- `gemini_hydrogen_free`
- `github_coding`
- `providers`
- `terminal_runner`

### `tests/test_coding_routes.py`

- `coding_checkpoints`
- `coding_routes`
- `external_development`
- `terminal_runner`

### `tests/test_coding_worker_dependencies.py`

- No imports of other local Python modules detected.

### `tests/test_custom_api_chat_snapshot.py`

- `calendar_approval`
- `chat`
- `custom_api_connections`
- `gmail_approval`
- `providers`
- `task_approval`

### `tests/test_custom_api_connections.py`

- `custom_api_connections`
- `provider_credentials`
- `providers`

### `tests/test_custom_api_sdk_boundary.py`

- `custom_api_connections`
- `providers`

### `tests/test_custom_api_transactions.py`

- `app`
- `custom_api_connections`
- `provider_keychain`
- `providers`

### `tests/test_custom_api_transport.py`

- `custom_api_connections`
- `custom_api_transport`
- `provider_credentials`
- `providers`

### `tests/test_document_generation.py`

- `app`
- `mcp_client`
- `mcp_server`

### `tests/test_execution_status.py`

- `storage`

### `tests/test_gemini_hydrogen.py`

- `gemini_hydrogen_free`
- `storage`

### `tests/test_gemini_hydrogen_provider.py`

- `providers`

### `tests/test_github_coding.py`

- `github_coding`
- `terminal_runner`

### `tests/test_github_credential_validation.py`

- `coding_routes`

### `tests/test_gmail_digest.py`

- `gmail_digest`

### `tests/test_google_approvals.py`

- `app`
- `calendar_approval`
- `task_approval`

### `tests/test_intent_assessment.py`

- `intent_assessment`

### `tests/test_intent_recovery_review_regressions.py`

- `chat`
- `intent_assessment`

### `tests/test_modelscope_provider.py`

- `app`
- `providers`

### `tests/test_preferences.py`

- `preferences`
- `storage`

### `tests/test_project_memory_ui.py`

- `chat`

### `tests/test_provider_compatibility.py`

- `providers`

### `tests/test_provider_configuration.py`

- `app`
- `preferences`
- `provider_configuration`
- `providers`
- `storage`
- `workflows`

### `tests/test_provider_credentials.py`

- `app`
- `provider_credentials`
- `providers`

### `tests/test_provider_execution_snapshot.py`

- `custom_api_connections`
- `providers`

### `tests/test_provider_keychain.py`

- `app`
- `provider_keychain`
- `providers`

### `tests/test_repository_index_generation.py`

- No imports of other local Python modules detected.

### `tests/test_school_timetable.py`

- `calendar_approval`
- `school_timetable`

### `tests/test_storage.py`

- `storage`

### `tests/test_storage_project_memory.py`

- `storage`
- `workplace_memory`

### `tests/test_terminal_runner.py`

- `terminal_runner`

### `tests/test_tool_loading.py`

- `tool_loading`

### `tests/test_tool_routing.py`

- `chat`

### `tests/test_workflows.py`

- `storage`
- `workflows`

### `tests/test_workplace_memory.py`

- `workplace_memory`

### `tests/test_workplace_memory_security.py`

- `pgp_adversarial_cases`
- `storage`
- `workplace_memory`

### `tool_loading.py`

- `apps`

### `tools.py`

- `apps`
- `mcp_client`
- `providers`
- `storage`

### `web_search.py`

- No imports of other local Python modules detected.

### `workflows.py`

- `apps`

### `workplace_memory.py`

- `storage`

## JavaScript imports

### `static/app.js`

- No static ES module imports or CommonJS `require()` calls detected.

### `static/coding.js`

- `).addEventListener(`
- `, `

### `static/service-worker.js`

- No static ES module imports or CommonJS `require()` calls detected.

## Frontend CDN assets

- `https://aistudio.google.com/apikey`
- `https://api.example.com/v1`
- `https://cdn.jsdelivr.net/npm/dompurify/dist/purify.min.js`
- `https://cdn.jsdelivr.net/npm/marked/marked.min.js`
- `https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js`
- `https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/highlight.min.js`
- `https://cdnjs.cloudflare.com/ajax/libs/highlight.js/11.11.1/styles/github-dark.min.css`
- `https://console.groq.com/keys`
- `https://openrouter.ai/settings/keys`

## Rust crate imports

### `src-tauri/build.rs`

- No top-level `use` declarations detected.

### `src-tauri/src/lib.rs`

- `std`
- `tauri`
- `tauri_plugin_deep_link`

### `src-tauri/src/main.rs`

- No top-level `use` declarations detected.

## Declared external dependencies

### Python

- `fastapi==0.162.7`
- `uvicorn==0.54.0`
- `python-dotenv==1.2.4`
- `google-auth-oauthlib==1.5.0`
- `google-api-python-client==2.202.0`
- `openai==3.51.0`
- `google-genai==3.9.0`
- `mcp==1.30.0`
- `anyio==4.16.0`
- `pydantic==2.14.3`
- `python-multipart==0.0.33`
- `ddgs==9.16.1`
- `httpx==0.28.1`
- `httpcore==1.0.9`
- `lxml==6.1.3`
- `markdown-it-py==4.2.0`
- `pypdf==7.1.0`
- `reportlab==5.1.0`
- `python-docx==1.2.0`
- `openpyxl==3.1.5`
- `python-pptx==1.0.2`
- `keyring==25.7.0; sys_platform == "darwin"`
- `commonmark==0.9.1`

### JavaScript

- `@tauri-apps/cli ^2.12.4 (devDependencies)`

### Rust

- `serde_json 1.0 (dependencies)`
- `serde 1.0 (dependencies)`
- `log 0.4 (dependencies)`
- `tauri 2.12.5 (dependencies)`
- `tauri-plugin-log 2 (dependencies)`
- `tauri-plugin-deep-link 2 (dependencies)`
- `tauri-build 2.7.4 (build-dependencies)`

## Runtime call relationships

See [Architecture](ARCHITECTURE.md) and [Data Flow](DATA_FLOW.md). This generated file deliberately does not infer runtime calls from imports.

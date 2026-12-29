#!/usr/bin/env python3
"""Generate repository inventory, symbol index, and dependency map."""
from __future__ import annotations

import ast
import re
import subprocess
import json
import tomllib
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"

EXCLUDED_PARTS = {
    ".git", ".venv", "node_modules", "__pycache__", "target",
    "gen", ".pytest_cache", ".mypy_cache",
}
EXCLUDED_NAMES = {
    ".env", "api_debug.log", "conversations.db", "google_calendar_token.json",
    "google_oauth_state.json", "pending_calendar_events.json",
    "pending_gmail_messages.json", ".DS_Store",
}

def _snapshot_files():
    """Enumerate safe files when the worker has a source snapshot but no .git metadata."""
    return sorted(
        path.relative_to(ROOT).as_posix()
        for path in ROOT.rglob("*")
        if not path.is_symlink() and path.is_file()
        and safe_path(path.relative_to(ROOT).as_posix())
    )


def git_output(*args):
    # The isolated coding worker receives a commit-pinned source archive, not
    # a .git directory. Inventory that exact materialized snapshot instead of
    # treating it as an empty repository. Normal developer checkouts continue
    # to use Git's tracked/untracked state.
    if not (ROOT / ".git").exists():
        return _snapshot_files() if args == ("ls-files",) else []
    result = subprocess.run(
        ["git", *args], cwd=ROOT, text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    return result.stdout.splitlines() if result.returncode == 0 else []

def safe_path(value):
    path = Path(value)
    return (
        not any(part in EXCLUDED_PARTS for part in path.parts)
        and path.name not in EXCLUDED_NAMES
        and not path.name.endswith((".pyc", ".sqlite", ".sqlite3"))
    )

def file_purpose(name):
    """Return a useful description for every file eligible for the inventory."""
    purposes = {
        "gemini_hydrogen_free.py": "Provides the policy-gated Gemini Hydrogen Interactions adapter, completion-time project/evidence verification, immutable dispatch snapshots, and data screening for isolated developer Coding Mode.",
        "coding_app.py": "Isolated local Developer Coding Mode FastAPI surface; excludes general chat and enables Hydrogen only after server-side Free Tier checks.",
        "github_coding.py": "Implements the authenticated GitHub broker used by Coding Mode to read repository content and issues, publish approved changes, and manage pull requests.",
        "docs/EXTENSION_MANIFEST.md": "Extension package format and manifest contract.",
        "CONTRIBUTING.md": "Contribution workflow and bug reporting.",
        ".github/pull_request_template.md": "Pull request checklist.",
        ".github/workflows/checks.yml": "Runs offline checks on pushes and pull requests.",
        "apps.py": "Logical app registry and stable capability metadata.",
        "preferences.py": "Validated response-detail preferences and persistence.",
        "tests/test_storage.py": "Tests conversation persistence with a temporary database.",
        "tests/test_workflows.py": "Tests saved workflow validation, inputs, and prompts.",
        ".env.example": "Template for local environment variables.",
        ".gitignore": "Excludes local secrets, data, caches, and generated files.",
        "calculations.py": "Decimal calculations and unit conversions.",
        "agent.py": "Agent orchestration and execution logic.",
        "app.py": "FastAPI application, HTTP routes, and static hosting.",
        "backend.spec": "PyInstaller backend packaging configuration.",
        "dist/backend": "Packaged backend executable for desktop distribution.",
        "backend_launcher.py": "Entry point for backend and MCP server processes.",
        "calendar_approval.py": "Pending Google Calendar actions and approval handling.",
        "chat.py": "Chat API, streaming, provider calls, and tool orchestration.",
        "coding_agent.py": "Isolated issue-to-patch coding worker and model interaction loop.",
        "coding_chain.py": "Bounded multi-provider coding stages, verified checkpoint recovery, and workplace-memory handoff.",
        "coding_cursor.py": "Authoritative shared validation for opaque provider Interaction cursor components.",
        "coding_routes.py": "Local coding-mode API routes, run lifecycle, and approvals.",
        "coding_sandbox/Dockerfile": "Builds the isolated coding workspace image from immutable multi-platform Node.js and Python OCI digests and a hash-verified Python dependency lock.",
        "coding_sandbox/policy.py": "Defines the coding workspace source allowlist, path-safety checks, and per-file and aggregate source limits.",
        "coding_sandbox/worker.py": "Implements trusted in-container file listing, reading, searching, snapshotting, and bounded edits for the isolated coding workspace.",
        "scripts/start-coding.sh": "Starts the separate loopback-only Coding Mode listener on port 8001 and issues a per-session token without restarting the main application.",
        "coding_checkpoints.py": "Persistent checkpoints for resumable isolated coding sessions.",
        "external_development.py": "Export and import helpers for external coding workflows.",
        "terminal_runner.py": "Isolated Docker workspace, command execution, and patch handling.",
        "gmail_approval.py": "Pending Gmail messages and attachment approval handling.",
        "gmail_digest.py": "Gmail message digest retrieval and summarization.",
        "google_integrations.py": "Google OAuth, Calendar, Tasks, and Gmail API operations.",
        "intent_assessment.py": "Provider-agnostic intent assessment and clarification recovery.",
        "mcp_client.py": "MCP client connection and tool invocation.",
        "mcp_server.py": "MCP server and local integration tool definitions.",
        "provider_configuration.py": "Provider configuration and model-selection settings.",
        "provider_credentials.py": "Provider credential lookup and validation.", "custom_api_connections.py": "Validates, stores, and resolves user-managed OpenAI-compatible API connection profiles without persisting credentials.",
        "custom_api_transport.py": "Pins credentialed custom API connections to validated public DNS addresses while preserving TLS hostname verification.",
        "provider_keychain.py": "macOS Keychain storage for provider credentials.",
        "provider_ranking.py": "Ranks free providers by model capabilities and daily usage limits.",
        "providers.py": "Provider configuration, model selection, custom SDK authorization snapshots, default-deny response handling, and protected stream lifecycles.",
        "runtime.py": "Runtime resource and application data path resolution.",
        "scripts/build_coding_image.py": "Builds the isolated coding sandbox image for an explicitly selected Buildx platform.",
        "scripts/compile_coding_worker_lock.py": "Compiles the complete hash-locked Python dependency graph for the production Coding worker image.",
        "scripts/verify_coding_worker_lock.py": "Verifies pinned SHA-256 lock entries, direct dependency coverage, and installed worker package parity.",
        "scripts/verify_coding_image_inputs.py": "Verifies immutable multi-platform OCI base-image digests and supported target architectures.",
        "scripts/smoke_coding_sandbox.py": "Smoke tests the coding sandbox.",
        "school_timetable.py": "School timetable parsing and scheduling logic.",
        "storage.py": "SQLite persistence for conversations, project memory, provider usage, and the transactional Hydrogen Free Tier quota ledger.",
        "task_approval.py": "Google Tasks proposal and approval handling.",
        "workflows.py": "Validated saved-workflow definitions and chat prompts.",
        "test_mcp.py": "MCP client/server smoke-test script.",
        "tool_loading.py": "Tool package loading and metadata validation.",
        "tools.py": "Built-in tool definitions, MCP discovery, and dispatch.",
        "web_search.py": "Web search and webpage retrieval with URL validation.",
        "workplace_memory.py": "Bounded project-scoped memory retrieval and credential redaction.",
        "README.md": "Project overview, setup, usage, and development instructions.",
        "docs/ARCHITECTURE.md": "Implemented system components and architectural boundaries.",
        "docs/CLEANUP_AUDIT.md": "Cleanup findings, risks, and investigation candidates.",
        "docs/CODING_MODE.md": "Experimental local coding-mode behavior and security boundaries.",
        "docs/DATA_FLOW.md": "Main chat, approval, authentication, and tool execution flows.",
        "docs/DEPENDENCY_MAP.md": "Generated source imports and declared dependencies.",
        "docs/DEVELOPMENT_LOG.md": "Development progress and validation record.",
        "docs/FEATURE_GUIDE.md": "Feature behavior, implementation locations, and tests.",
        "docs/FEATURE_CODE_MAP.md": "Generated cross-layer feature implementation map.",
        "docs/FUNCTION_INDEX.md": "Generated function, class, method, and constant index.",
        "docs/README.md": "Documentation index and maintenance instructions.",
        "docs/REPOSITORY_MAP.md": "Generated file inventory with purpose and Git state.",
        "docs/EXTENSION_MANIFEST.md": "Extension package format and manifest contract.",
        "docs/PROVIDER_CREDENTIALS.md": "Provider credentials and secure storage documentation.",
        "docs/PROVIDER_CONFIGURATION.md": "Provider configuration and model selection documentation.",
        "docs/GMAIL_AND_TOOL_LOADING.md": "Gmail digest and tool-loading implementation documentation.",
        "scripts/check.py": "Checks source syntax and runs the offline unit suite.",
        "scripts/generate_code_map.py": "Generates repository, symbol, feature, and dependency indexes.",
        "scripts/start-web.sh": "Starts the local web development workflow.",
        "static/app.js": "Frontend chat, tools, files, usage, and approval interactions.",
        "static/coding.html": "Developer workspace page structure and coding-mode controls.",
        "static/coding.js": "Developer workspace interactions and coding-mode API requests.",
        "static/index.html": "Frontend document structure and external UI libraries.",
        "static/manifest.webmanifest": "Web app installation metadata and icons.",
        "static/service-worker.js": "Service worker route and cache lifecycle handling.",
        "static/style.css": "Frontend layout and visual styling.",
        "storage.py": "SQLite persistence for conversations, messages, and usage.",
        "src-tauri/.gitignore": "Excludes generated Rust and Tauri build artifacts.",
        "src-tauri/Cargo.lock": "Locked Rust dependency versions.",
        "src-tauri/Cargo.toml": "Rust package metadata and Tauri dependencies.",
        "src-tauri/build.rs": "Tauri build-time configuration.",
        "src-tauri/capabilities/default.json": "Default desktop application capabilities.",
        "src-tauri/src/lib.rs": "Tauri setup, backend process lifecycle, and deep links.",
        "src-tauri/src/main.rs": "Native desktop executable entry point.",
        "src-tauri/tauri.conf.json": "Desktop app, frontend, bundle, and resource configuration.",
        "package-lock.json": "Locked Node dependency tree.",
        "package.json": "Node package metadata and Tauri CLI dependency.",
        "requirements.txt": "Python runtime dependencies.",
        "requirements-test.txt": "Runtime dependency inputs plus test-only dependencies and independent parser oracles.",
        "requirements-coding-worker.lock": "Complete hash-verified runtime and test dependency lock for the production Coding worker image.",
    }
    if name in purposes:
        return purposes[name]
    if name.startswith("tests/") and name.endswith(".py"):
        subject = Path(name).stem.removeprefix("test_").replace("_", " ")
        return f"Automated regression tests for {subject}."
    if name.startswith("src-tauri/icons/"):
        return "Tauri desktop application icon asset."
    if name.startswith("static/icon-"):
        return "Web app icon asset."
    if name.startswith("docs/") and name.endswith(".md"):
        subject = Path(name).stem.replace("_", " ")
        return f"Project documentation for {subject}."
    if name.startswith("scripts/") and Path(name).suffix == ".py":
        subject = Path(name).stem.replace("_", " ")
        return f"Project maintenance script for {subject}."
    suffix_purposes = {
        ".py": "Python module",
        ".js": "JavaScript application script",
        ".html": "HTML application page",
        ".css": "Application stylesheet",
        ".rs": "Rust desktop application source",
        ".toml": "TOML package or build configuration",
        ".json": "JSON application or tooling configuration",
        ".yml": "YAML workflow configuration",
        ".yaml": "YAML configuration",
        ".md": "Project documentation",
        ".png": "Application image asset",
        ".ico": "Application icon asset",
        ".icns": "macOS application icon asset",
        ".webmanifest": "Web application manifest",
    }
    path = Path(name)
    description = suffix_purposes.get(path.suffix.lower())
    if description:
        subject = path.stem.replace("_", " ").replace("-", " ")
        return f"{description} for {subject}."
    return f"Repository support asset at {name}."


def inventory():
    tracked = set(git_output("ls-files"))
    status = git_output("status", "--short", "--untracked-files=all")
    untracked = {line[3:] for line in status if line.startswith("?? ")}

    entries = []
    for name in sorted(tracked | untracked):
        if not safe_path(name):
            continue
        path = ROOT / name
        if not path.is_file():
            continue

        category = (
            "Python" if path.suffix == ".py" else
            "JavaScript" if path.suffix == ".js" else
            "CSS" if path.suffix == ".css" else
            "HTML" if path.suffix == ".html" else
            "Rust" if path.suffix == ".rs" else
            "Configuration" if path.name in {
                "package.json", "Cargo.toml", "tauri.conf.json",
                "requirements.txt", "requirements-test.txt", "backend.spec",
            } or path.suffix in {".toml", ".json", ".yaml", ".yml"} else
            "Documentation" if path.suffix == ".md" else
            "Other"
        )
        entries.append((
            name, category, file_purpose(name),
            "untracked" if name in untracked else "tracked"
        ))
    return entries


def python_symbols(path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return []

    result = []

    def walk(nodes, prefix="", include_constants=True):
        for node in nodes:
            if include_constants and isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    if isinstance(target, ast.Name) and target.id.isupper():
                        result.append((node.lineno, "constant", prefix + target.id))

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                kind = "class" if isinstance(node, ast.ClassDef) else (
                    "async function" if isinstance(node, ast.AsyncFunctionDef) else "function"
                )
                result.append((node.lineno, kind, prefix + node.name))
                if isinstance(node, ast.ClassDef):
                    walk(node.body, prefix + node.name + ".", True)
                else:
                    walk(node.body, prefix + node.name + ".", False)

    walk(tree.body)
    return sorted(result, key=lambda item: (item[0], item[1], item[2]))



def js_symbols(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []

    result = []
    function_patterns = [
        re.compile(r"^\s*(?:async\s+)?function\s+([A-Za-z_$][\w$]*)\s*\("),
        re.compile(
            r"^\s*(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*"
            r"(?:async\s*)?(?:function\b|\([^)]*\)\s*=>|[A-Za-z_$][\w$]*\s*=>)"
        ),
    ]
    constant_pattern = re.compile(
        r"^\s*(?:const|let|var)\s+([A-Z][A-Z0-9_]+)\s*="
    )

    for number, line in enumerate(lines, 1):
        function_match = next(
            (pattern.search(line) for pattern in function_patterns
             if pattern.search(line)),
            None
        )
        if function_match:
            result.append((number, "function", function_match.group(1)))
            continue

        constant_match = constant_pattern.search(line)
        if constant_match:
            result.append((number, "constant", constant_match.group(1)))

    return result


def rust_symbols(path):
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return []

    result = []
    constant_pattern = re.compile(
        r"^\s*(?:pub\s+)?(?:const|static)\s+(\w+)"
    )
    pattern = re.compile(
        r"^\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)|"
        r"^\s*(?:pub\s+)?(struct|enum)\s+(\w+)|"
        r"^\s*impl(?:<[^>]+>)?\s+([\w:<>]+)"
    )

    for number, line in enumerate(lines, 1):
        constant_match = constant_pattern.search(line)
        if constant_match:
            result.append((number, "constant", constant_match.group(1)))

        match = pattern.search(line)
        if match:
            if match.group(1):
                result.append((number, "function", match.group(1)))
            elif match.group(2):
                result.append((number, match.group(2), match.group(3)))
            else:
                result.append((number, "impl", match.group(4)))

    return result


def imports(path):
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError):
        return set()

    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module.split(".")[0])
    return found

def javascript_imports(path):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()

    patterns = [
        r"\bfrom\s*[\"']([^\"']+)[\"']",
        r"\bimport\s*[\"']([^\"']+)[\"']",
        r"\brequire\(\s*[\"']([^\"']+)[\"']\s*\)",
    ]
    found = set()
    for pattern in patterns:
        found.update(re.findall(pattern, text))
    return found

def rust_imports(path):
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return set()

    return set(re.findall(r"(?m)^\s*(?:pub\s+)?use\s+([A-Za-z_]\w*)", text))


def frontend_external_assets():
    path = ROOT / "static" / "index.html"
    if not path.exists():
        return set()
    text = path.read_text(encoding="utf-8")
    return set(re.findall(r"https?://[^\s\"'<>]+", text))

def declared_dependencies():
    result = {"Python": [], "JavaScript": [], "Rust": []}

    for requirements in (
        ROOT / "requirements.txt",
        ROOT / "requirements-test.txt",
    ):
        if requirements.exists():
            for line in requirements.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#") and not line.startswith("-r "):
                    result["Python"].append(line)

    package = ROOT / "package.json"
    if package.exists():
        data = json.loads(package.read_text(encoding="utf-8"))
        for section in ("dependencies", "devDependencies"):
            for name, version in data.get(section, {}).items():
                result["JavaScript"].append(f"{name} {version} ({section})")

    cargo = ROOT / "src-tauri" / "Cargo.toml"
    if cargo.exists():
        data = tomllib.loads(cargo.read_text(encoding="utf-8"))
        for section in ("dependencies", "build-dependencies"):
            for name, value in data.get(section, {}).items():
                version = value.get("version", "unspecified") if isinstance(value, dict) else value
                result["Rust"].append(f"{name} {version} ({section})")

    return result



def generate_feature_code_map():
    """Generate a cross-layer implementation trace for major application features."""
    output = [
        "# Feature Code Map",
        "",
        "> Generated by `scripts/generate_code_map.py`. Line numbers are resolved from the current working tree.",
        "> This is a static navigation aid, not a complete runtime call graph.",
        "",
        "## Usage board",
        "",
        "### End-to-end request and rendering path",
        "",
        "1. `static/index.html` defines the Usage page and its DOM containers.",
        "2. `static/app.js` wires navigation and refresh events.",
        "3. `showUsage()` opens the page and calls `refreshUsage()`.",
        "4. `refreshUsage()` calls `POST /api/usage/refresh`, then `GET /api/usage`.",
        "5. `app.py` refreshes provider quota information and returns daily and turn data.",
        "6. `storage.py` supplies aggregated usage and turn records from SQLite.",
        "7. `refreshUsage()` renders summary cards, provider status, model rows, and reset countdowns.",
        "8. `static/style.css` controls the page layout, cards, table, and responsive behavior.",
        "",
    ]

    def read_lines(relative):
        path = ROOT / relative
        try:
            return path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return []

    def section(title, relative, patterns):
        lines = read_lines(relative)
        output.extend([f"### {title} — `{relative}`", ""])
        found = 0
        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if not stripped:
                continue
            for pattern, label in patterns:
                if re.search(pattern, line):
                    output.append(f"- **L{number}** {label}: `{stripped[:180]}`")
                    found += 1
                    break
        if not found:
            output.append("- No matching declarations found.")
        output.append("")

    section("Page structure", "static/index.html", [
        (r'id="usage-page"', "Usage page"),
        (r'id="usage-summary"', "Summary container"),
        (r'id="provider-status"', "Provider status container"),
        (r'id="usage-rows"', "Model rows container"),
        (r'id="refresh-usage"', "Refresh control"),
        (r'class="usage-table-wrap"', "Table wrapper"),
    ])

    section("Frontend behavior", "static/app.js", [
        (r'function showUsage\b', "Page navigation"),
        (r'function showChat\b', "Return navigation"),
        (r'function updateResetCountdowns\b', "Reset countdown renderer"),
        (r'function refreshUsage\b', "Usage data loading and rendering"),
        (r'function isDailyLimitReached\b', "Daily quota status"),
        (r'function hasKnownDailyLimit\b', "Quota availability check"),
        (r'function quotaText\b', "Quota formatting"),
        (r'usageNav\.addEventListener', "Usage navigation event"),
        (r'refresh-usage.*addEventListener|addEventListener.*refreshUsage', "Refresh event"),
        (r'fetch\(["\']/api/usage', "Usage API request"),
    ])

    section("Backend API and refresh", "app.py", [
        (r'@app\.(?:get|post)\(["\']/api/usage', "Usage route"),
        (r'^def daily_usage\b', "Usage API handler"),
        (r'^def refresh_usage\b', "Provider refresh handler"),
        (r'^def refresh_openrouter_usage\b', "OpenRouter quota lookup"),
        (r'^def _int_header\b', "Provider header parser"),
        (r'\b(?:get_daily_usage|get_turn_usage|record_usage)\(', "Storage interaction"),
    ])

    section("Usage persistence and aggregation", "storage.py", [
        (r'^def record_usage\b', "Daily quota persistence"),
        (r'^def record_provider_request\b', "Rolling request event persistence"),
        (r'^def get_daily_usage\b', "Daily and rolling usage aggregation"),
        (r'^def record_turn_usage\b', "Turn usage persistence"),
        (r'^def get_turn_usage\b', "Turn statistics aggregation"),
        (r'usage_events', "Rolling usage event table/query"),
        (r'usage_daily', "Daily quota table/query"),
        (r'usage_turns', "Turn statistics table/query"),
    ])

    section("Usage styling", "static/style.css", [
        (r'^\.usage-page\b', "Page layout"),
        (r'^\.usage-heading\b', "Page heading"),
        (r'^\.usage-summary\b', "Summary grid"),
        (r'^\.usage-card\b', "Summary cards"),
        (r'^\.usage-section\b', "Section layout"),
        (r'^\.usage-table', "Model table"),
        (r'^\.provider-status-grid\b', "Provider grid"),
        (r'^\.provider-status-card\b', "Provider cards"),
        (r'@media', "Responsive breakpoint"),
    ])

    output.extend([
        "## Current redesign targets",
        "",
        "| Problem | Implementation to change |",
        "|---|---|",
        "| Model table forces horizontal scrolling | `static/index.html`, `static/app.js`, `static/style.css` |",
        "| Summary cards do not use available width | `static/style.css` |",
        "| Provider cards are visually oversized | `static/style.css` |",
        "| Usage values and unknown limits need clearer presentation | `static/app.js` |",
        "",
        "## How to use this map",
        "",
        "1. Start with the relevant feature section instead of searching the entire repository.",
        "2. Open only the listed source ranges and their immediate dependencies.",
        "3. Change the smallest set of layers necessary.",
        "4. Regenerate the map after edits and verify that its line references still resolve.",
        "5. Treat regex-discovered references as navigation hints; verify behavior in source before changing it.",
        "",
    ])

    output.extend([
        "## Provider configuration, custom API connections, and ModelScope",
        "",
        "- **Provider discovery and routing:** `providers.py` owns provider registration, account model discovery, and the selected provider/model capability resolver. `app.py` exposes provider and free-model catalogs; ModelScope catalog failures remain distinguishable from a valid empty account catalog, and ModelScope's catalog classification stays `available` rather than `free`.",
        "- **Custom connection registry:** `custom_api_connections.py` validates normalized HTTPS endpoint metadata and persists profiles through a size-bounded, owner-only atomic registry. The registry contains no credentials. `app.py` validates credentials outside the registry lock, then rechecks profile identity, endpoint, and a lifecycle generation before committing. Endpoint replacement, deletion, and disconnection invalidate in-flight validations under the shared lifecycle lock; `providers.py` snapshots inference endpoint configuration and its session/Keychain credential under the same lifecycle lock. Profile mutations retain compensating credential rollback when registry persistence fails.",
        "- **Credential and inference transport:** `provider_credentials.py` and `providers.py` both construct `ValidatedHTTPTransport` for custom endpoint requests. `custom_api_transport.py` resolves all A/AAAA answers for each new TCP connection, rejects the entire answer set if any address is restricted, and connects to a validated numeric IP while preserving the original TLS hostname/SNI. Redirects, environment proxies, and unchecked retries are disabled.",
        "- **Custom SDK authorization boundary (OpenAI Python 3.51.0):** `providers.py` admits each supported operation under a profile-generation lease and validates the pinned client snapshot before dispatch. Response results default-deny unknown/client-bearing types; HTTPX parse targets, binary wrappers, pagination pages, Realtime managers and async deferred SDK calls are rejected. Safe raw metadata is detached, SDK exceptions are sanitized, and stream/deferred-response lifetimes retain the lease through cleanup. Realtime and pagination are intentionally unavailable; the Python proxy is not a same-process sandbox against arbitrary reflection.",
        "- **Chat capability enforcement:** `providers.py` caches successful account catalogs for 90 seconds fresh and retains them for a bounded 15-minute stale-if-error window, keyed by provider and a one-way credential fingerprint. A transient non-ModelScope metadata failure may permit text-only inference for a previously catalogued or safely configured model with tools and images disabled; a successful catalog exclusion remains authoritative, while ModelScope account-catalog and authentication errors remain explicit. `app.py` loads independent provider-status catalogs concurrently. `chat.py` fails closed for unverified tool and image capabilities and rejects unsolicited tool calls before execution. Custom connection edits invalidate frontend catalog/model selection state.",
        "- **ModelScope capability evidence:** `providers.py` uses authoritative per-model metadata where present and an explicit, exact-ID Qwen image registry otherwise. Unknown image and tool capabilities are false; no model-family prefix is treated as proof. The provider's account catalog is not represented as universally free.",
        "- **Regression coverage:** `tests/test_custom_api_transport.py`, `tests/test_custom_api_transactions.py`, `tests/test_modelscope_provider.py`, `tests/test_custom_api_connections.py`, and `tests/test_chat_intent_assessment.py` cover DNS/IP classes, DNS rebinding and mixed answers, TLS SNI, failed credential/registry mutations, account catalog errors, capability metadata, and actual chat request construction.",
        "",
    ])

    output.extend([
        "## Project-scoped workplace memory",
        "",
        "- **Composer association:** `static/index.html` and `static/app.js` expose a default-off one-turn checkbox; `chat.py` validates and propagates the key to saved user and assistant messages.",
        "- **Persistence and retrieval:** `storage.py` maintains an incrementally readable `messages.content_bytes` BLOB mirror, strictly validates storage class and UTF-8 through `Connection.blobopen()` reads of at most 8,192 bytes before full-body materialization, and applies the same validation boundary to ordinary conversation, retry and project transcript readers. Startup title migrations consume only a 512-byte mirror prefix. Project-memory retrieval enforces exact project-key and permitted-role filters in SQL, the exact four-column body projection, and the 500-row/250,000-character budgets. `chat.py` revalidates and reserves retry snapshots under `BEGIN IMMEDIATE`; database triggers block concurrent message/attachment/project mutations through provider dispatch. Retry completion atomically inserts the assistant response and deletes the reservation in one `BEGIN IMMEDIATE` transaction, preventing a new user turn from interleaving between release and response persistence; insert failure rolls back and retains the reservation. Empty or whitespace-only final provider output is a failed retry unless the application produced approval/digest content; its visible error response uses the same atomic completion. Tool-call-only intermediate responses continue through the tool loop. Successful retry state is recorded before chunks are yielded, so a client disconnect cannot leave a committed retry running. Pre-stream setup failures and streaming termination release the reservation through idempotent cleanup. The reservation is process-scoped and requires a single application process per shared SQLite database. `workplace_memory.py` omits conversation-level title/activity metadata and redacts complete message content before excerpt clipping with a case-insensitive line-oriented PGP armor state machine. Strict standalone private/secret key and subkey delimiters are separated from broader malformed-header candidates; recognizable missing, truncated, embedded, punctuated, suffixed, or split-line private openers fail closed from the affected physical line. Nested/ambiguous armor and malformed, mismatched, premature, repeated, orphan, or missing footer structures fail closed. Post-footer prose, quotations, and Markdown examples containing BEGIN PGP are not structural boundaries; only independently validated complete public/private armor establishes one. Valid standalone public armor and unambiguous safe context are preserved. This is bounded delimiter sanitization, not arbitrary-secret detection.",
        "- **Coding-mode opt-in:** `static/coding.html` and `static/coding.js` send an independent default-off run option; `coding_routes.py`, `coding_chain.py`, and `coding_agent.py` carry bounded, explicitly untrusted historical context to the model.",
        "- **Regression coverage:** `tests/test_storage_project_memory.py`, `tests/test_workplace_memory.py`, `tests/test_workplace_memory_security.py`, `tests/test_chat_intent_assessment.py`, and `tests/test_project_memory_ui.py` cover storage projection, mixed-scope body/title/timestamp isolation, retry attachment snapshot reuse, retrieval, redaction, and opt-in boundaries.",
        "",
    ])

    section("Dedicated local application", "coding_app.py", [
        (r"hydrogen_free_surface", "Server-only Free Tier developer-surface flag"),
        (r"include_router", "Coding-only router registration"),
    ])
    section("Hydrogen Free Tier project and Interactions adapter", "gemini_hydrogen_free.py", [
        (r"^class HydrogenEvidenceSnapshot", "Immutable project/operator/quota evidence snapshot"),
        (r"^def _validate_hydrogen_evidence\b", "Pure local attestation and quota timestamp validation"),
        (r"^def verify_project\b", "Google project verification and completion-time freshness check"),
        (r"^def validate_dispatch_evidence_snapshot\b", "Post-lock local dispatch-boundary freshness authorization"),
        (r"^def assert_safe_text\b", "Issue/context secret and personal-data screening"),
        (r"^def assert_safe_snapshot\b", "Public source/checkpoint snapshot screening"),
        (r"^def safe_tool_result\b", "Function argument and tool-output screening"),
        (r"^class GeminiHydrogenFreeAdapter", "Official Google GenAI Interactions adapter"),
        (r"^    def create\(", "Streaming, function calling, usage and per-hop continuation"),
    ])
    section("Hydrogen quota ledger and dispatch boundary", "storage.py", [
        (r"^HYDROGEN_QUOTA_SCHEMA_VERSION", "Snapshot-bound quota ledger schema"),
        (r"^def _ensure_hydrogen_free_quota_schema\b", "Atomic schema migration for evidence-bound reservations"),
        (r"^def reserve_hydrogen_free_request\b", "Reservation fingerprint and earliest-expiry persistence"),
        (r"^def dispatch_hydrogen_free_request\b", "Post-BEGIN IMMEDIATE evidence gate and durable dispatch marker"),
        (r"^def settle_hydrogen_free_request\b", "Provider-reported/unknown usage settlement"),
        (r"^def release_hydrogen_free_request\b", "Undispatched-reservation-only release"),
    ])
    section("Coding route authorization and data boundary", "coding_routes.py", [
        (r"^def hydrogen_free_surface\b", "Dedicated application authorization"),
        (r"^def _validate_start\b", "Canonical model/surface/fallback/memory restrictions"),
        (r"^def _start_snapshot\b", "Public source and checkpoint sanitization"),
        (r"^def authorize_start\b", "One-time server-side start authorization"),
    ])
    section("Coding orchestration and recovery", "coding_chain.py", [
        (r"^def hydrogen_free_candidate\b", "Verified Free Tier developer candidate"),
        (r"^def hydrogen_quota_info\b", "Project/model-specific quota values and unknown state"),
        (r"^def authorize\b", "Dispatch-time project and model revalidation"),
        (r"^def run_chain\b", "Single-model Hydrogen routing and checkpoint continuation"),
    ])
    section("Normal Chat exclusion", "chat.py", [
        (r"^def decide_extensions\b", "Extension-assessment server-side Hydrogen denial"),
        (r"^def chat\b", "Normal Chat server-side Hydrogen denial"),
    ])

    output.extend([
        "## Gemini 4 Hydrogen Standard Free Tier",
        "",
        "- **Surface:** coding_app.py is the isolated local developer application. The standard Frisbee application keeps hydrogen_free_surface=False; the dedicated server alone sets it true. Hydrogen is not included in the general model catalog or /api/free-models.",
        "- **Identity:** providers.py classifies gemini-4-hydrogen as developer-only by canonical model identity, independent of provider-qualified aliases or :free suffixes.",
        "- **Eligibility:** gemini_hydrogen_free.py verifies API-key ownership, Resource Manager v3 identity, disabled Cloud Billing and model availability, then checks a fresh clock after all Google requests and binds the four operator attestations plus configured quota observations into an immutable evidence snapshot. AI Studio tier, Prepay, operator eligibility and API Client audience remain operator-attested, not Google API verified.",
        "- **Data boundary:** Hydrogen uses a verified public GitHub source snapshot only. Issue text, source, checkpoints, model function arguments and host tool results are screened before Interactions serialization; workplace memory is rejected.",
        "- **Execution:** the official GenAI Interactions adapter declares host-side functions only; coding_agent.py validates and executes them in the existing Docker workspace. Provider interaction/continuation IDs are cursors, not task authority.",
        "- **Quota and recovery:** RPM, input TPM and RPD each require independent project-bound timestamped operator evidence. storage.py binds each reservation to the evidence fingerprint and expiry, then revalidates all evidence locally after BEGIN IMMEDIATE and again before transaction commit; no Google network request occurs under the writer lock. Unknown metrics stay unknown; the ledger tracks local reservations and provider-reported input usage, not Google's entitlement or quota. 429/503/network failures checkpoint without retry or fallback.",
        "",
    ])

    (DOCS / "FEATURE_CODE_MAP.md").write_text(
        "\n".join(output), encoding="utf-8"
    )


def main():
    DOCS.mkdir(exist_ok=True)
    files = inventory()

    inventory_lines = [
        "# Repository Map",
        "",
        "> Generated by `.venv/bin/python scripts/generate_code_map.py`. Do not edit this file manually.",
        "",
        f"Inventory entries: **{len(files)}** (tracked and visible untracked files).",
        "",
        "| Path | Category | Purpose | Git state |",
        "|---|---|---|---|",
    ]
    inventory_lines += [f"| `{name}` | {category} | {purpose} | {state} |" for name, category, purpose, state in files]
    inventory_lines += [
        "",
        "## Exclusions",
        "",
        "This inventory excludes secrets, local databases, pending-action data, Finder metadata, "
        "Python bytecode, virtual environments, dependency directories, caches, and generated "
        "Tauri output. It lists paths only and never reads secret or user-data contents.",
        "",
        "Ignored local directories such as `.venv/`, `node_modules/`, and `src-tauri/gen/` "
        "are intentionally not expanded.",
        "",
    ]
    (DOCS / "REPOSITORY_MAP.md").write_text("\n".join(inventory_lines), encoding="utf-8")

    symbol_lines = [
        "# Function and Symbol Index",
        "",
        "> Generated by `.venv/bin/python scripts/generate_code_map.py`. Line numbers refer to the current working tree.",
        "",
        "Python symbols are extracted with the standard-library AST. JavaScript and Rust "
        "symbols and constants use declaration-pattern matching; these sections are best-effort and may "
        "not include every nested, overloaded, or dynamically declared symbol.",
        "",
    ]
    for language, suffixes, extractor in [
        ("Python", {".py"}, python_symbols),
        ("JavaScript", {".js"}, js_symbols),
        ("Rust", {".rs"}, rust_symbols),
    ]:
        symbol_lines += [f"## {language}", ""]
        for name, category, purpose, state in files:
            path = ROOT / name
            if path.suffix not in suffixes:
                continue
            symbols = extractor(path)
            if symbols:
                symbol_lines += [f"### `{name}`", "", "| Line | Kind | Symbol |", "|---:|---|---|"]
                symbol_lines += [f"| {line} | {kind} | `{symbol}` |" for line, kind, symbol in symbols]
                symbol_lines.append("")
    (DOCS / "FUNCTION_INDEX.md").write_text("\n".join(symbol_lines), encoding="utf-8")

    local_modules = {Path(name).stem for name, _, _, _ in files if name.endswith(".py")}
    dependency_lines = [
        "# Dependency Map",
        "",
        "> Generated from source imports and declared dependency manifests. Static inventory only; "
        "it does not represent runtime call relationships.",
        "",
        "## Local Python module imports",
        "",
    ]
    for name, _, _, _ in files:
        if not name.endswith(".py"):
            continue
        deps = sorted(imports(ROOT / name) & local_modules - {Path(name).stem})
        dependency_lines += [f"### `{name}`", ""]
        dependency_lines += [f"- `{dep}`" for dep in deps] if deps else ["- No imports of other local Python modules detected."]
        dependency_lines.append("")

    dependency_lines += ["## JavaScript imports", ""]
    js_files = [name for name, _, _, _ in files if name.endswith(".js")]
    for name in js_files:
        deps = sorted(javascript_imports(ROOT / name))
        dependency_lines += [f"### `{name}`", ""]
        dependency_lines += [f"- `{dep}`" for dep in deps] if deps else [
            "- No static ES module imports or CommonJS `require()` calls detected."
        ]
        dependency_lines.append("")

    dependency_lines += ["## Frontend CDN assets", ""]
    cdn_assets = sorted(frontend_external_assets())
    dependency_lines += [f"- `{url}`" for url in cdn_assets] if cdn_assets else [
        "- No external CDN assets detected."
    ]
    dependency_lines.append("")

    dependency_lines += ["## Rust crate imports", ""]
    rust_files = [name for name, _, _, _ in files if name.endswith(".rs")]
    for name in rust_files:
        deps = sorted(rust_imports(ROOT / name))
        dependency_lines += [f"### `{name}`", ""]
        dependency_lines += [f"- `{dep}`" for dep in deps] if deps else [
            "- No top-level `use` declarations detected."
        ]
        dependency_lines.append("")

    dependency_lines += ["## Declared external dependencies", ""]
    for language, entries in declared_dependencies().items():
        dependency_lines += [f"### {language}", ""]
        dependency_lines += [f"- `{entry}`" for entry in entries] if entries else [
            "- No dependencies declared in the inspected manifest."
        ]
        dependency_lines.append("")

    dependency_lines += [
        "## Runtime call relationships",
        "",
        "See [Architecture](ARCHITECTURE.md) and [Data Flow](DATA_FLOW.md). "
        "This generated file deliberately does not infer runtime calls from imports.",
        "",
    ]
    (DOCS / "DEPENDENCY_MAP.md").write_text("\n".join(dependency_lines), encoding="utf-8")

    print(f"Generated docs/REPOSITORY_MAP.md ({len(files)} files)")
    print("Generated docs/FUNCTION_INDEX.md")
    generate_feature_code_map()
    print("Generated docs/FEATURE_CODE_MAP.md")
    print("Generated docs/DEPENDENCY_MAP.md")

if __name__ == "__main__":
    main()

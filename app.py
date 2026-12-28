import os
import httpx
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import uuid
from pathlib import Path
from runtime import RESOURCE_DIR, ENV_FILE
from dotenv import load_dotenv

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from chat import router as chat_router
from coding_routes import router as coding_router
from apps import get_app_catalog
from preferences import (
    PreferencesConflict,
    PreferencesError,
    load_preferences,
    reset_preferences,
    save_preferences as save_user_preferences,
)
from storage import (
    init_db,
    create_conversation,
    list_conversations,
    get_conversation,
    get_daily_usage,
    get_turn_usage,
    record_usage,
    get_execution,
    append_execution_event,
    resolve_execution_approval,
    create_workflow_run,
    delete_workflow,
    get_workflow,
    get_workflow_run,
    finish_workflow_run_for_execution,
    list_workflow_runs,
    list_recent_workflow_runs,
    list_workflows,
    save_workflow,
)
from provider_ranking import ranked_providers
from provider_configuration import (
    ConfigurationConflict,
    ConfigurationError,
    apply_app_configuration,
    export_app_configuration,
    load_configuration,
    preview_app_configuration,
    save_configuration,
)
from providers import provider_preference, provider_enabled
from provider_keychain import (
    KeychainError,
    read_saved_credential,
    save_saved_credential,
    delete_saved_credential,
)
from provider_credentials import (
    validate_provider_key,
    CredentialValidationError,
)
from providers import (
    SESSION_PROVIDER_KEYS,
    SESSION_PROVIDER_VALIDATION,
    CUSTOM_API_CONNECTION_GENERATIONS,
    credential_status,
    provider_key,
    EXTERNAL_CONNECTIONS,
    FREE_TIER_PAGES,
    discover_free_models,
    PROVIDERS,
    get_provider_client,
    get_provider_model,
    get_available_models,
    provider_config,
    all_provider_configs,
    ModelScopeDiscoveryError,
    is_developer_only_model,
)
from custom_api_connections import (
    CustomAPIConnectionBusy,
    CustomAPIConnectionError,
    CustomAPIConnectionPersistenceError,
    LOCK as CUSTOM_API_CONNECTION_LOCK,
    advance_custom_api_connection_generation,
    custom_api_execution_lease,
    custom_api_profile_mutation,
    create_custom_api_connection,
    delete_custom_api_connection,
    get_custom_api_connection,
    list_custom_api_connections,
    new_connection_id,
    public_custom_api_connection,
    update_custom_api_connection,
    validate_custom_api_connection,
)
from tools import get_all_tool_definitions, execute_tool
from workflows import (
    WorkflowError,
    build_workflow_prompt,
    validate_workflow,
    validate_workflow_inputs,
    workflow_apps,
    workflow_revision,
)
from calendar_approval import (
    get_pending_calendar_event, discard_pending_calendar_event,
    update_pending_calendar_event_times, calendar_event_is_all_day,
)
from gmail_approval import (
    consume_pending_gmail_message, discard_pending_gmail_message,
    get_pending_gmail_message, validate_attachments,
)
from google_integrations import (
    start_google_oauth,
    finish_google_oauth,
    google_calendar_status,
    create_calendar_event,
    get_calendar_event,
    update_calendar_event,
    delete_calendar_event,
    disconnect_google_calendar,
    google_gmail_status,
    send_gmail_message,
)


load_dotenv(ENV_FILE, override=True)

app = FastAPI(title="Frisbee")
app.state.hydrogen_free_surface = False



BASE_DIR = RESOURCE_DIR

init_db()

app.mount(
    "/static",
    StaticFiles(directory=BASE_DIR / "static"),
    name="static"
)


@app.get("/service-worker.js")
async def service_worker():
    return FileResponse(
        BASE_DIR / "static" / "service-worker.js",
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-cache",
            "Service-Worker-Allowed": "/"
        }
    )


app.include_router(chat_router)
app.include_router(coding_router)


def record_execution_approval(run_ids, *, failed=False, detail):
    """Resolve each originating run through the atomic storage transition."""
    for run_id in set(filter(None, run_ids)):
        try:
            status = resolve_execution_approval(
                run_id,
                failed=failed,
                detail=detail,
            )
            if status in {"completed", "failed"}:
                finish_workflow_run_for_execution(
                    run_id, approved=status == "completed"
                )
        except Exception as error:
            # Do not turn a completed external action into an apparent failure.
            print(
                f"Execution status update failed for run {run_id}: "
                f"{type(error).__name__}",
                flush=True,
            )


@app.get("/")
async def home():
    html = (BASE_DIR / "static" / "index.html").read_text()
    style_version = (BASE_DIR / "static" / "style.css").stat().st_mtime_ns
    html = html.replace("{{ style_version }}", str(style_version))
    return HTMLResponse(
        content=html,
        headers={"Cache-Control": "no-cache"}
    )


FILE_BROWSER_ROOT = BASE_DIR.resolve()
DOCUMENTS_ROOT = (Path.home() / "Documents" / "My AI Agent").resolve()
DOCUMENTS_ROOT.mkdir(parents=True, exist_ok=True)

FILE_BROWSER_EXCLUDED_DIRS = {
    ".git", ".venv", "__pycache__", "node_modules",
    "target", "dist", ".pytest_cache", ".mypy_cache",
    ".ruff_cache",
}
FILE_BROWSER_MAX_SIZE = 1_000_000


def resolve_browser_path(relative_path: str = "") -> Path:
    target = (FILE_BROWSER_ROOT / relative_path).resolve()

    if not target.is_relative_to(FILE_BROWSER_ROOT):
        raise HTTPException(status_code=403, detail="Access outside the project directory is not allowed.")

    parts = target.relative_to(FILE_BROWSER_ROOT).parts
    if any(
        part.startswith(".")
        or part in FILE_BROWSER_EXCLUDED_DIRS
        or part.startswith(("google_calendar_token", "google_calendar_signin_", "pending_google_tasks.sqlite3"))
        or part == "google_oauth_state.json"
        or part.lower().endswith((".db", ".sqlite", ".sqlite3", ".pem", ".key", ".p12", ".pfx"))
        for part in parts
    ):
        raise HTTPException(status_code=403, detail="This file or directory is not available.")

    return target


def _documents_root() -> Path:
    return Path(DOCUMENTS_ROOT).expanduser().resolve()


def resolve_documents_path(relative_path: str = "") -> Path:
    root = _documents_root()
    target = (root / relative_path).resolve()
    if not target.is_relative_to(root):
        raise HTTPException(status_code=403, detail="Access outside the documents folder is not allowed.")
    if any(part.startswith(".") for part in target.relative_to(root).parts):
        raise HTTPException(status_code=403, detail="Hidden files are not available.")
    return target


@app.get("/api/documents")
def browse_documents(path: str = ""):
    root = _documents_root()
    directory = resolve_documents_path(path)
    if not directory.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a directory.")

    items = []
    try:
        for entry in directory.iterdir():
            try:
                if entry.is_symlink():
                    continue
                item_path = resolve_documents_path(
                    entry.name if directory == root else str(entry.relative_to(root))
                )
                if not item_path.exists() or not (item_path.is_dir() or item_path.is_file()):
                    continue
                items.append({
                    "name": item_path.name,
                    "path": item_path.relative_to(root).as_posix(),
                    "type": "directory" if item_path.is_dir() else "file",
                    "size": None if item_path.is_dir() else item_path.stat().st_size,
                    "modified": item_path.stat().st_mtime,
                })
            except (OSError, HTTPException):
                continue
    except OSError as error:
        raise HTTPException(status_code=400, detail=str(error))

    items.sort(key=lambda item: (item["type"] != "directory", item["name"].lower()))
    parts = directory.relative_to(root).parts
    return {
        "path": "/".join(parts),
        "parent": "/".join(parts[:-1]) if parts else None,
        "items": items,
    }


@app.get("/api/documents/download")
def download_document(path: str):
    target = resolve_documents_path(path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")
    return FileResponse(
        target, filename=target.name, media_type="application/octet-stream",
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
    )


@app.get("/api/documents/pdf")
def preview_pdf(path: str):
    target = resolve_documents_path(path)
    if not target.is_file():
        raise HTTPException(404, "File not found.")
    with target.open("rb") as stream:
        if target.suffix.lower() != ".pdf" or stream.read(5) != b"%PDF-":
            raise HTTPException(415, "This file is not a PDF.")
    return FileResponse(target, media_type="application/pdf",
                        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"})


@app.get("/api/documents/content")
def read_document_content(path: str, layout: bool = False):
    from zipfile import BadZipFile

    from docx.opc.exceptions import PackageNotFoundError
    from pypdf.errors import PdfReadError

    documents_root = Path(DOCUMENTS_ROOT).resolve()
    target = resolve_documents_path(path)
    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    size = target.stat().st_size
    if size > 5_000_000:
        raise HTTPException(status_code=413, detail="File is too large to preview (maximum 5 MB).")

    try:
        suffix = target.suffix.lower()
        preview = None

        if suffix == ".docx":
            from docx import Document
            document = Document(target)
            content = "\n".join(
                paragraph.text for paragraph in document.paragraphs
            )
            if layout:
                from docx.table import Table
                from docx.text.paragraph import Paragraph

                preview = []
                for item in document.iter_inner_content():
                    if isinstance(item, Paragraph):
                        preview.append({"kind": "paragraph", "style": item.style.name,
                                        "text": item.text})
                    elif isinstance(item, Table):
                        preview.append({"kind": "table", "rows": [
                            [cell.text for cell in row.cells] for row in item.rows
                        ]})
            for table in document.tables:
                content += "\n\n" + "\n".join(
                    " | ".join(cell.text for cell in row.cells)
                    for row in table.rows
                )

        elif suffix == ".pdf":
            from pypdf import PdfReader
            with target.open("rb") as stream:
                reader = PdfReader(stream)
                content = "\n\n".join(page.extract_text() or "" for page in reader.pages)
            if not content.strip():
                raise ValueError("This PDF contains no extractable text. Download the original to view it.")

        elif suffix == ".xlsx":
            from openpyxl import load_workbook
            workbook = load_workbook(target, read_only=True, data_only=True)
            try:
                sections = []
                preview = [] if layout else None
                for sheet in workbook.worksheets:
                    rows = [
                        ["" if value is None else str(value) for value in row]
                        for row in sheet.iter_rows(values_only=True)
                    ]
                    sections.append(f"[{sheet.title}]\n" + "\n".join(" | ".join(row) for row in rows))
                    if layout:
                        preview.append({"kind": "table", "title": sheet.title, "rows": rows})
                content = "\n\n".join(sections)
            finally:
                workbook.close()

        elif suffix == ".pptx":
            from pptx import Presentation
            presentation = Presentation(target)
            slides = []
            preview = [] if layout else None
            for index, slide in enumerate(presentation.slides, 1):
                texts = [
                    shape.text for shape in slide.shapes
                    if getattr(shape, "has_text_frame", False) and shape.text.strip()
                ]
                slides.append(f"[Slide {index}]\n" + "\n".join(texts))
                if layout:
                    preview.append({"kind": "slide", "title": f"Slide {index}", "shapes": [
                        {"text": shape.text, "left": 100 * shape.left / presentation.slide_width,
                         "top": 100 * shape.top / presentation.slide_height,
                         "width": 100 * shape.width / presentation.slide_width,
                         "height": 100 * shape.height / presentation.slide_height,
                         "heading": slide.shapes.title is not None and shape.shape_id == slide.shapes.title.shape_id}
                        for shape in slide.shapes if getattr(shape, "has_text_frame", False) and shape.text.strip()
                    ], "aspect": presentation.slide_width / presentation.slide_height})
            content = "\n\n".join(slides)

        else:
            content = target.read_text(encoding="utf-8-sig")
            if "\x00" in content:
                raise UnicodeError("Binary file")

    except (UnicodeError, OSError, ValueError, ImportError, PdfReadError, BadZipFile, PackageNotFoundError, KeyError) as error:
        raise HTTPException(status_code=415, detail="This file cannot be previewed: " + str(error))

    return {
        "name": target.name,
        "path": target.relative_to(_documents_root()).as_posix(),
        "size": size,
        "content": content,
        **({"layout": preview} if layout else {}),
    }


@app.get("/api/files")
def browse_files(path: str = ""):
    directory = resolve_browser_path(path)

    if not directory.is_dir():
        raise HTTPException(status_code=400, detail="Path is not a directory.")

    items = []
    try:
        for entry in directory.iterdir():
            try:
                item_path = resolve_browser_path(str(entry.relative_to(FILE_BROWSER_ROOT)))
                if not item_path.exists():
                    continue

                is_directory = item_path.is_dir()
                if not is_directory and not item_path.is_file():
                    continue

                relative = item_path.relative_to(FILE_BROWSER_ROOT).as_posix()
                items.append({
                    "name": item_path.name,
                    "path": relative,
                    "type": "directory" if is_directory else "file",
                    "size": None if is_directory else item_path.stat().st_size,
                    "modified": item_path.stat().st_mtime,
                })
            except (OSError, HTTPException):
                continue
    except OSError as error:
        raise HTTPException(status_code=400, detail=str(error))

    items.sort(key=lambda item: (item["type"] != "directory", item["name"].lower()))

    current = directory.relative_to(FILE_BROWSER_ROOT).as_posix()
    return {
        "path": "" if current == "." else current,
        "parent": str(Path(current).parent).replace(".", "", 1) if current != "." else None,
        "items": items,
    }


@app.get("/api/files/content")
def read_browser_file(path: str):
    target = resolve_browser_path(path)

    if not target.is_file():
        raise HTTPException(status_code=404, detail="File not found.")

    size = target.stat().st_size
    if size > FILE_BROWSER_MAX_SIZE:
        raise HTTPException(status_code=413, detail="File is too large to preview (maximum 1 MB).")

    try:
        content = target.read_text(encoding="utf-8")
        if "\\x00" in content:
            raise UnicodeError("Binary file")
    except (UnicodeError, OSError):
        raise HTTPException(status_code=415, detail="This file cannot be previewed as text.")

    return {
        "name": target.name,
        "path": target.relative_to(FILE_BROWSER_ROOT).as_posix(),
        "size": size,
        "content": content,
    }


@app.get("/health")
async def health():
    return {"status": "online", "app": "My AI Agent"}


@app.get("/api/conversations")
def conversations():
    return list_conversations()


@app.post("/api/conversations")
def new_conversation():
    conversation_id = create_conversation()
    return {"id": conversation_id}


@app.get("/api/conversations/{conversation_id}")
def conversation_detail(conversation_id: str):
    result = get_conversation(conversation_id)

    if not result:
        raise HTTPException(status_code=404, detail="Conversation not found")

    return result


@app.get("/api/free-models")
def check_free_models(provider: str = "openrouter"):
    config = provider_config(provider)
    if config is None:
        raise HTTPException(422, "Unknown provider.")
    if not provider_enabled(provider):
        raise HTTPException(409, "This provider is disabled or removed.")
    try:
        models = [
            item for item in discover_free_models(provider)
            if not is_developer_only_model(item.get("id"))
        ]
    except ModelScopeDiscoveryError as error:
        raise HTTPException(
            error.status_code, detail=error.safe_message
        ) from None
    except Exception:
        label = config["name"]
        raise HTTPException(
            502,
            f"Could not verify the model catalog for {label}. Check the connection and API key, then retry.",
        ) from None
    custom = bool(config.get("custom_api"))
    return {
        "provider": provider,
        "models": models,
        "source": "user-configured" if custom else FREE_TIER_PAGES.get(provider) or config.get("setup_url"),
        "catalog_type": "configured" if custom else config.get("catalog_type", "free"),
        "configured": bool(provider_key(provider)),
    }


@app.get("/api/free-providers")
def check_free_providers():
    try:
        return {"providers": ranked_providers()}
    except (httpx.HTTPError, ValueError, TypeError, KeyError) as error:
        raise HTTPException(502, "The public provider directory is unavailable. Try again.") from error



def require_local_provider_request(request):
    from urllib.parse import urlsplit

    origin = request.headers.get("origin")
    method = getattr(request, "method", "").upper()
    originless_same_origin_get = (
        origin is None
        and method == "GET"
        and request.headers.get("sec-fetch-site", "").lower() == "same-origin"
    )

    origin_is_valid = originless_same_origin_get
    if origin is not None:
        try:
            parsed_origin = urlsplit(origin)
            origin_is_valid = (
                origin == f"{request.url.scheme}://{request.url.netloc}"
                and parsed_origin.hostname == request.url.hostname
                and parsed_origin.scheme == request.url.scheme
            )
        except ValueError:
            origin_is_valid = False

    if (
        not request.client
        or request.client.host not in {"127.0.0.1", "::1"}
        or request.url.hostname not in {
            "127.0.0.1", "::1", "localhost"
        }
        or not origin_is_valid
    ):
        raise HTTPException(
            403,
            "Open Frisbee directly on this computer "
            "to manage API connections.",
        )


@app.post("/api/provider-connection/{provider}")
def connect_provider(provider: str, request: Request, body: dict):
    require_local_provider_request(request)
    config = provider_config(provider)
    if config is None:
        raise HTTPException(404, "Unsupported provider.")

    custom_connection_id = None
    custom_endpoint = None
    custom_generation = None
    if config.get("custom_api"):
        custom_record = config.get("custom_record") or {}
        custom_connection_id = custom_record.get("id")
        custom_endpoint = config.get("base_url")
        if custom_connection_id != provider or not custom_endpoint:
            raise HTTPException(409, "Custom API connection changed. Reload and retry.")
        # Snapshot profile identity, endpoint, and generation under the lock.
        # Release it before the remote credential-validation request.
        with CUSTOM_API_CONNECTION_LOCK:
            current = provider_config(provider)
            current_record = (current or {}).get("custom_record") or {}
            if (
                current is None
                or not current.get("custom_api")
                or current_record.get("id") != custom_connection_id
                or current.get("base_url") != custom_endpoint
            ):
                raise HTTPException(409, "Custom API connection changed. Reload and retry.")
            custom_generation = _CUSTOM_API_CREDENTIAL_GENERATIONS.get(
                custom_connection_id, 0
            )

    key = body.get("key")
    if custom_connection_id is not None:
        try:
            # Credential validation is itself an upstream request. Admit it
            # against the captured profile generation so endpoint/profile
            # mutation cannot commit while the candidate key is in flight.
            # The registry lock is used only for the local recheck and is
            # released before validate_provider_key performs network I/O.
            with custom_api_execution_lease(custom_connection_id):
                with CUSTOM_API_CONNECTION_LOCK:
                    current = provider_config(provider)
                    current_record = (current or {}).get("custom_record") or {}
                    if (
                        current is None
                        or not current.get("custom_api")
                        or current_record.get("id") != custom_connection_id
                        or current.get("base_url") != custom_endpoint
                        or _CUSTOM_API_CREDENTIAL_GENERATIONS.get(
                            custom_connection_id, 0
                        ) != custom_generation
                    ):
                        raise HTTPException(
                            409,
                            "The custom API connection changed before credential validation. Reload and retry.",
                        )
                state = validate_provider_key(
                    provider,
                    key,
                    allow_unverified=body.get("allow_unverified") is True,
                    custom_endpoint=custom_endpoint,
                )
        except CustomAPIConnectionBusy as error:
            raise HTTPException(409, str(error)) from None
        except CredentialValidationError as error:
            raise HTTPException(error.status_code, str(error)) from None
    else:
        try:
            state = validate_provider_key(
                provider,
                key,
                allow_unverified=body.get("allow_unverified") is True,
            )
        except CredentialValidationError as error:
            raise HTTPException(error.status_code, str(error)) from None

    if custom_connection_id is not None:
        # A changed/deleted profile, disconnect, or competing connection
        # invalidates this result. Never commit it to a different endpoint.
        try:
            with custom_api_profile_mutation(custom_connection_id):
                with CUSTOM_API_CONNECTION_LOCK:
                    current = provider_config(provider)
                    current_record = (current or {}).get("custom_record") or {}
                    if (
                        current is None
                        or not current.get("custom_api")
                        or current_record.get("id") != custom_connection_id
                        or current.get("base_url") != custom_endpoint
                        or _CUSTOM_API_CREDENTIAL_GENERATIONS.get(
                            custom_connection_id, 0
                        ) != custom_generation
                    ):
                        raise HTTPException(
                            409,
                            "The custom API connection changed while its credential was being validated. Reconnect and retry.",
                        )
                    try:
                        old_credential = _snapshot_custom_api_credential(provider)
                    except KeychainError as error:
                        raise HTTPException(503, str(error)) from None
                    try:
                        if body.get("persist_key") is True:
                            save_saved_credential(provider, key, state)
                            SESSION_PROVIDER_KEYS.pop(provider, None)
                            SESSION_PROVIDER_VALIDATION.pop(provider, None)
                        else:
                            SESSION_PROVIDER_KEYS[provider] = key
                            SESSION_PROVIDER_VALIDATION[provider] = state
                        advance_custom_api_connection_generation(provider)
                    except (KeychainError, CustomAPIConnectionError) as error:
                        _rollback_custom_api_credential(provider, old_credential)
                        if isinstance(error, KeychainError):
                            raise HTTPException(503, str(error)) from None
                        raise HTTPException(409, str(error)) from None
        except CustomAPIConnectionBusy as error:
            raise HTTPException(409, str(error)) from None
    elif body.get("persist_key") is True:
        try:
            save_saved_credential(provider, key, state)
        except KeychainError as error:
            raise HTTPException(503, str(error)) from None
        SESSION_PROVIDER_KEYS.pop(provider, None)
        SESSION_PROVIDER_VALIDATION.pop(provider, None)
    else:
        SESSION_PROVIDER_KEYS[provider] = key
        SESSION_PROVIDER_VALIDATION[provider] = state
    return credential_status(provider)


@app.delete("/api/provider-connection/{provider}")
def disconnect_provider(provider: str, request: Request):
    require_local_provider_request(request)
    config = provider_config(provider)
    if config is None:
        raise HTTPException(404, "Unsupported provider.")

    if config.get("custom_api"):
        try:
            with custom_api_profile_mutation(provider):
                with CUSTOM_API_CONNECTION_LOCK:
                    current = provider_config(provider)
                    if current is None or not current.get("custom_api"):
                        raise HTTPException(404, "Custom API connection not found.")
                    snapshot = _snapshot_custom_api_credential(provider)
                    try:
                        # Clear both backends so an old Keychain key is not
                        # exposed after the active session credential is removed.
                        delete_saved_credential(provider)
                        SESSION_PROVIDER_KEYS.pop(provider, None)
                        SESSION_PROVIDER_VALIDATION.pop(provider, None)
                        advance_custom_api_connection_generation(provider)
                    except (KeychainError, CustomAPIConnectionError) as error:
                        _rollback_custom_api_credential(provider, snapshot)
                        if isinstance(error, KeychainError):
                            raise HTTPException(503, str(error)) from None
                        raise HTTPException(409, str(error)) from None
        except CustomAPIConnectionBusy as error:
            raise HTTPException(409, str(error)) from None
    elif provider in SESSION_PROVIDER_KEYS:
        SESSION_PROVIDER_KEYS.pop(provider, None)
        SESSION_PROVIDER_VALIDATION.pop(provider, None)
    else:
        try:
            delete_saved_credential(provider)
        except KeychainError as error:
            raise HTTPException(503, str(error)) from None
    return credential_status(provider)


_CUSTOM_CREDENTIAL_MISSING = object()
# Compatibility alias retained for the existing credential transaction tests;
# profile-registry mutations advance the same lifecycle revision in the owner.
_CUSTOM_API_CREDENTIAL_GENERATIONS = CUSTOM_API_CONNECTION_GENERATIONS


def _snapshot_custom_api_credential(connection_id):
    return {
        "saved": read_saved_credential(connection_id),
        "session_key": SESSION_PROVIDER_KEYS.get(
            connection_id, _CUSTOM_CREDENTIAL_MISSING
        ),
        "session_validation": SESSION_PROVIDER_VALIDATION.get(
            connection_id, _CUSTOM_CREDENTIAL_MISSING
        ),
    }


def _restore_custom_api_credential(connection_id, snapshot):
    saved = snapshot["saved"]
    try:
        if saved is None:
            delete_saved_credential(connection_id)
        else:
            save_saved_credential(
                connection_id, saved["key"], saved["state"]
            )
    finally:
        # Restore the in-memory half even if Keychain rollback fails. The
        # endpoint remains unchanged; the caller reports incomplete persistent
        # rollback and blocks the mutation response.
        for mapping, field in (
            (SESSION_PROVIDER_KEYS, "session_key"),
            (SESSION_PROVIDER_VALIDATION, "session_validation"),
        ):
            value = snapshot[field]
            if value is _CUSTOM_CREDENTIAL_MISSING:
                mapping.pop(connection_id, None)
            else:
                mapping[connection_id] = value


def _rollback_custom_api_credential(connection_id, snapshot):
    try:
        _restore_custom_api_credential(connection_id, snapshot)
    except KeychainError:
        raise HTTPException(
            503,
            "The connection mutation failed and its credential rollback could not be confirmed. Revalidate this connection before using it.",
        ) from None


@app.get("/api/custom-api-connections")
def list_custom_api_connections_endpoint(request: Request):
    require_local_provider_request(request)
    try:
        return {
            "connections": [
                {
                    **public_custom_api_connection(item),
                    **credential_status(item["id"]),
                }
                for item in list_custom_api_connections()
            ]
        }
    except CustomAPIConnectionError as error:
        raise HTTPException(422, str(error)) from None


@app.post("/api/custom-api-connections")
def create_custom_api_connection_endpoint(request: Request, body: dict):
    require_local_provider_request(request)
    allowed = {
        "name", "base_url", "model_ids", "default_model",
        "supports_tools", "supports_image", "enabled", "key",
        "allow_unverified", "persist_key",
    }
    if not isinstance(body, dict) or set(body) - allowed or not {
        "name", "base_url", "model_ids", "key"
    }.issubset(body):
        raise HTTPException(422, "Provide a name, HTTPS base URL, model IDs, and API key.")

    try:
        clean = validate_custom_api_connection({
            key: body[key] for key in (
                "name", "base_url", "model_ids", "default_model",
                "supports_tools", "supports_image", "enabled",
            ) if key in body
        })
    except CustomAPIConnectionError as error:
        raise HTTPException(422, str(error)) from None

    connection_id = new_connection_id()
    try:
        state = validate_provider_key(
            connection_id,
            body["key"],
            allow_unverified=body.get("allow_unverified") is True,
            custom_endpoint=clean["base_url"],
        )
    except CredentialValidationError as error:
        raise HTTPException(error.status_code, str(error)) from None

    try:
        with custom_api_profile_mutation(connection_id):
            with CUSTOM_API_CONNECTION_LOCK:
                try:
                    if body.get("persist_key") is True:
                        save_saved_credential(connection_id, body["key"], state)
                    else:
                        SESSION_PROVIDER_KEYS[connection_id] = body["key"]
                        SESSION_PROVIDER_VALIDATION[connection_id] = state
                    record = create_custom_api_connection(
                        {
                            field: value for field, value in clean.items()
                            if field != "protocol"
                        },
                        connection_id=connection_id,
                    )
                except (KeychainError, CustomAPIConnectionError, CustomAPIConnectionPersistenceError) as error:
                    SESSION_PROVIDER_KEYS.pop(connection_id, None)
                    SESSION_PROVIDER_VALIDATION.pop(connection_id, None)
                    try:
                        delete_saved_credential(connection_id)
                    except KeychainError:
                        raise HTTPException(
                            503,
                            "Connection creation failed and credential cleanup could not be confirmed.",
                        ) from None
                    if isinstance(error, CustomAPIConnectionPersistenceError):
                        raise HTTPException(503, str(error)) from None
                    if isinstance(error, KeychainError):
                        raise HTTPException(503, str(error)) from None
                    raise HTTPException(422, str(error)) from None
    except CustomAPIConnectionBusy as error:
        raise HTTPException(409, str(error)) from None

    return {
        **public_custom_api_connection(record),
        **credential_status(connection_id),
    }


@app.put("/api/custom-api-connections/{connection_id}")
def update_custom_api_connection_endpoint(
    connection_id: str, request: Request, body: dict
):
    require_local_provider_request(request)
    if not isinstance(body, dict) or set(body) - {
        "name", "base_url", "model_ids", "default_model",
        "supports_tools", "supports_image", "enabled",
    }:
        raise HTTPException(422, "Invalid custom API connection settings.")
    try:
        clean = validate_custom_api_connection(body)
    except CustomAPIConnectionError as error:
        raise HTTPException(422, str(error)) from None

    try:
        with custom_api_profile_mutation(connection_id):
            with CUSTOM_API_CONNECTION_LOCK:
                existing = get_custom_api_connection(connection_id)
                if not existing:
                    raise HTTPException(404, "Custom API connection not found.")
                endpoint_changed = clean["base_url"] != existing["base_url"]
                snapshot = None
                try:
                    if endpoint_changed:
                        # Snapshot both stores before invalidating the old
                        # endpoint's credential. A failed registry commit
                        # restores the exact credential and association.
                        snapshot = _snapshot_custom_api_credential(connection_id)
                        delete_saved_credential(connection_id)
                        SESSION_PROVIDER_KEYS.pop(connection_id, None)
                        SESSION_PROVIDER_VALIDATION.pop(connection_id, None)
                    _previous, updated = update_custom_api_connection(
                        connection_id,
                        {key: value for key, value in clean.items() if key != "protocol"},
                    )
                except (CustomAPIConnectionError, CustomAPIConnectionPersistenceError, KeychainError) as error:
                    if snapshot is not None:
                        _rollback_custom_api_credential(connection_id, snapshot)
                    if isinstance(error, CustomAPIConnectionPersistenceError):
                        raise HTTPException(503, str(error)) from None
                    if isinstance(error, KeychainError):
                        raise HTTPException(503, str(error)) from None
                    raise HTTPException(422, str(error)) from None
    except CustomAPIConnectionBusy as error:
        raise HTTPException(409, str(error)) from None

    return {
        **public_custom_api_connection(updated),
        **credential_status(connection_id),
    }


@app.delete("/api/custom-api-connections/{connection_id}")
def delete_custom_api_connection_endpoint(
    connection_id: str, request: Request
):
    require_local_provider_request(request)
    try:
        with custom_api_profile_mutation(connection_id):
            with CUSTOM_API_CONNECTION_LOCK:
                existing = get_custom_api_connection(connection_id)
                if not existing:
                    raise HTTPException(404, "Custom API connection not found.")
                snapshot = None
                try:
                    snapshot = _snapshot_custom_api_credential(connection_id)
                    delete_saved_credential(connection_id)
                    SESSION_PROVIDER_KEYS.pop(connection_id, None)
                    SESSION_PROVIDER_VALIDATION.pop(connection_id, None)
                    deleted = delete_custom_api_connection(connection_id)
                except (CustomAPIConnectionError, CustomAPIConnectionPersistenceError, KeychainError) as error:
                    if snapshot is not None:
                        _rollback_custom_api_credential(connection_id, snapshot)
                    if isinstance(error, CustomAPIConnectionPersistenceError):
                        raise HTTPException(503, str(error)) from None
                    if isinstance(error, KeychainError):
                        raise HTTPException(503, str(error)) from None
                    raise HTTPException(422, str(error)) from None
    except CustomAPIConnectionBusy as error:
        raise HTTPException(409, str(error)) from None
    return {"deleted": bool(deleted)}


@app.get("/api/provider-configuration")
def export_provider_configuration():
    try:
        return load_configuration(PROVIDERS)
    except ConfigurationError as error:
        raise HTTPException(422, str(error)) from None


@app.put("/api/provider-configuration")
def import_provider_configuration(request: Request, body: dict):
    require_local_provider_request(request)

    try:
        return save_configuration(body, PROVIDERS)
    except ConfigurationError as error:
        raise HTTPException(422, str(error)) from None


@app.get("/api/configuration")
def export_app_configuration_endpoint():
    try:
        return export_app_configuration(
            PROVIDERS, get_all_tool_definitions()
        )
    except ConfigurationError as error:
        raise HTTPException(422, str(error)) from None


@app.get("/api/preferences")
def preferences_endpoint(request: Request):
    require_local_provider_request(request)
    try:
        return load_preferences()
    except PreferencesError as error:
        raise HTTPException(422, str(error)) from None


@app.put("/api/preferences")
def update_preferences_endpoint(request: Request, body: dict):
    require_local_provider_request(request)
    try:
        return save_user_preferences(
            body, request.headers.get("if-match")
        )
    except PreferencesConflict as error:
        raise HTTPException(409, str(error)) from None
    except PreferencesError as error:
        raise HTTPException(422, str(error)) from None


@app.post("/api/preferences/reset")
def reset_preferences_endpoint(request: Request):
    require_local_provider_request(request)
    try:
        return reset_preferences(request.headers.get("if-match"))
    except PreferencesConflict as error:
        raise HTTPException(409, str(error)) from None
    except PreferencesError as error:
        raise HTTPException(422, str(error)) from None


@app.post("/api/configuration/preview")
def preview_app_configuration_endpoint(request: Request, body: dict):
    require_local_provider_request(request)

    try:
        return preview_app_configuration(
            body, PROVIDERS, get_all_tool_definitions()
        )
    except ConfigurationError as error:
        raise HTTPException(422, str(error)) from None


@app.put("/api/configuration")
def import_app_configuration_endpoint(request: Request, body: dict):
    require_local_provider_request(request)

    try:
        return apply_app_configuration(
            body,
            PROVIDERS,
            get_all_tool_definitions(),
            request.headers.get("if-match"),
        )
    except ConfigurationConflict as error:
        raise HTTPException(409, str(error)) from None
    except ConfigurationError as error:
        raise HTTPException(422, str(error)) from None


@app.get("/api/workflows")
def workflows_endpoint():
    return list_workflows()


@app.get("/api/workflow-runs")
def recent_workflow_runs_endpoint():
    return list_recent_workflow_runs()


@app.post("/api/workflows")
def create_workflow_endpoint(request: Request, body: dict):
    require_local_provider_request(request)
    try:
        definition = validate_workflow(
            body, get_all_tool_definitions()
        )
    except WorkflowError as error:
        raise HTTPException(422, str(error)) from None

    workflow_id = str(uuid.uuid4())
    try:
        return save_workflow(
            workflow_id, definition, workflow_revision(definition)
        )
    except sqlite3.Error as error:
        raise HTTPException(
            503, "Could not save the workflow."
        ) from error


@app.get("/api/workflows/{workflow_id}")
def get_workflow_endpoint(workflow_id: str):
    item = get_workflow(workflow_id)
    if not item:
        raise HTTPException(404, "Workflow not found.")
    return item


@app.put("/api/workflows/{workflow_id}")
def update_workflow_endpoint(
    workflow_id: str, request: Request, body: dict
):
    require_local_provider_request(request)
    existing = get_workflow(workflow_id)
    if not existing:
        raise HTTPException(404, "Workflow not found.")
    expected_revision = request.headers.get("if-match")
    if expected_revision != existing["revision"]:
        raise HTTPException(
            409, "Workflow changed after it was loaded. Reload before saving."
        )
    try:
        definition = validate_workflow(
            body, get_all_tool_definitions()
        )
        return save_workflow(
            workflow_id,
            definition,
            workflow_revision(definition),
            expected_revision=expected_revision,
        )
    except WorkflowError as error:
        raise HTTPException(422, str(error)) from None
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    except sqlite3.Error as error:
        raise HTTPException(503, "Could not save the workflow.") from error


@app.delete("/api/workflows/{workflow_id}")
def delete_workflow_endpoint(workflow_id: str, request: Request):
    require_local_provider_request(request)
    try:
        if not delete_workflow(workflow_id):
            raise HTTPException(404, "Workflow not found.")
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    return {"deleted": True}


@app.get("/api/workflows/{workflow_id}/runs")
def workflow_runs_endpoint(workflow_id: str):
    if not get_workflow(workflow_id):
        raise HTTPException(404, "Workflow not found.")
    return list_workflow_runs(workflow_id)


@app.post("/api/workflows/{workflow_id}/run")
def start_workflow_endpoint(
    workflow_id: str, request: Request, body: dict
):
    require_local_provider_request(request)
    item = get_workflow(workflow_id)
    if not item:
        raise HTTPException(404, "Workflow not found.")
    definitions = get_all_tool_definitions()
    if not isinstance(body, dict) or set(body) != {"inputs"}:
        raise HTTPException(422, "Invalid workflow run request.")
    try:
        definition = validate_workflow(item["definition"], definitions)
        inputs = validate_workflow_inputs(
            definition, body.get("inputs", {})
        )
    except WorkflowError as error:
        raise HTTPException(409, str(error)) from None

    conversation_id = create_conversation()
    run_id = str(uuid.uuid4())
    try:
        create_workflow_run(
            run_id,
            workflow_id,
            definition["version"],
            definition,
            inputs,
            conversation_id,
        )
    except sqlite3.Error as error:
        raise HTTPException(503, "Could not start the workflow.") from error
    return {
        "run_id": run_id,
        "workflow_id": workflow_id,
        "conversation_id": conversation_id,
        "status": "queued",
        "prompt": build_workflow_prompt(definition, inputs),
        "required_apps": workflow_apps(definition, definitions),
    }


@app.get("/api/workflow-runs/{run_id}")
def workflow_run_endpoint(run_id: str):
    run = get_workflow_run(run_id)
    if not run:
        raise HTTPException(404, "Workflow run not found.")
    return {
        key: run[key]
        for key in (
            "run_id", "workflow_id", "workflow_version", "status",
            "current_step_id", "conversation_id", "created_at",
            "updated_at", "error",
        )
    }


@app.get("/api/providers")
def provider_status():
    entries = list(all_provider_configs().items())
    enabled_states = [
        provider_enabled(provider_id) for provider_id, _config in entries
    ]

    # Start independent provider metadata requests together so one slow public
    # catalog does not block the status of every later provider.
    with ThreadPoolExecutor(max_workers=min(8, max(1, len(entries)))) as executor:
        futures = [
            executor.submit(
                get_available_models,
                provider_id,
                strict=provider_id == "modelscope",
            ) if enabled else None
            for (provider_id, _config), enabled in zip(entries, enabled_states)
        ]
        result = []
        for (provider_id, config), enabled, future in zip(
            entries, enabled_states, futures
        ):
            catalog_error = None
            try:
                models = future.result() if future is not None else []
            except ModelScopeDiscoveryError as error:
                # Keep other providers manageable when ModelScope is unavailable,
                # but never misrepresent the failure as a valid empty catalog.
                models = []
                catalog_error = {
                    "status_code": error.status_code,
                    "detail": error.safe_message,
                }
            result.append({
                "id": provider_id,
                "name": config["name"],
                "configuration": provider_preference(provider_id),
                "enabled": enabled,
                **credential_status(provider_id),
                "default_model": config["default_model"],
                "display_model": config.get("display_model", config["default_model"]),
                "setup_url": config.get("setup_url"),
                "key_variable": config.get("api_key"),
                "custom_api": bool(config.get("custom_api")),
                "catalog_type": config.get("catalog_type", "configured" if config.get("custom_api") else "free"),
                "show_in_provider_manager": bool(config.get("show_in_provider_manager")),
                "models": models,
                "catalog_error": catalog_error,
            })
    return result


@app.get("/api/tools")
def tools_status():
    definitions = get_all_tool_definitions()
    app_catalog = get_app_catalog(definitions)
    capability_lookup = {
        capability["tool_name"]: {
            "app_id": app["id"],
            "app_name": app["name"],
            "capability_id": capability["id"],
            "requires_approval": capability["requires_approval"],
        }
        for app in app_catalog
        for capability in app["capabilities"]
    }
    return [
        {
            "name": item["function"]["name"],
            "description": item["function"].get("description", ""),
            "parameters": item["function"].get("parameters", {}),
            "source": "MCP" if item["function"]["name"].startswith("mcp_") else "App-owned",
            "enabled": True,
            **capability_lookup.get(item["function"]["name"], {}),
        }
        for item in definitions
    ]


@app.get("/api/apps")
def apps_status():
    return get_app_catalog(get_all_tool_definitions())


@app.get("/api/tools/status")
def tools_server_status():
    definitions = get_all_tool_definitions()
    mcp_count = sum(
        item["function"]["name"].startswith("mcp_")
        for item in definitions
    )
    return {
        "mcp": {
            "connected": mcp_count > 0,
            "server": "MCP",
            "tool_count": mcp_count,
            "error": None if mcp_count else "No MCP tools discovered"
        }
    }


@app.post("/api/tools/{tool_name}/run")
def run_tool(tool_name: str, arguments: dict):
    if tool_name == "mcp_create_calendar_events":
        raise HTTPException(status_code=403, detail="Calendar events must be approved from the chat proposal.")
    available = {
        item["function"]["name"]
        for item in get_all_tool_definitions()
    }
    if tool_name not in available:
        raise HTTPException(status_code=404, detail="Tool not found")
    try:
        return {"success": True, "result": str(execute_tool(tool_name, arguments))}
    except Exception as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.get("/api/usage")
def daily_usage():
    return {
        "daily": get_daily_usage(),
        "turns": get_turn_usage()
    }

def refresh_openrouter_usage():
    api_key = provider_key("openrouter")
    if not api_key:
        raise ValueError("OPENROUTER_API_KEY is missing")

    response = httpx.get(
        "https://openrouter.ai/api/v1/key",
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=15
    )
    response.raise_for_status()
    return response.json().get("data", {})

@app.post("/api/usage/refresh")
def refresh_usage():
    results = {}

    for provider_id in ("groq", "gemini", "openrouter"):
        if not provider_enabled(provider_id):
            results[provider_id] = "disabled"
            continue
        try:
            model = get_provider_model(provider_id)

            if provider_id == "openrouter":
                quota = refresh_openrouter_usage().get(
                    "free_model_daily_requests", {}
                )

                record_usage(
                    provider_id,
                    model,
                    requests_limit=quota.get("limit"),
                    requests_remaining=quota.get("remaining")
                )

                results[provider_id] = "refreshed"
                continue

            if provider_id == "gemini":
                results[provider_id] = "local tracking"
                continue

            client = get_provider_client(provider_id)

            response = client.chat.completions.with_raw_response.create(
                model=model,
                messages=[{"role": "user", "content": "Reply OK."}],
                max_tokens=2
            )

            headers = response.headers

            record_usage(
                provider_id,
                model,
                requests_limit=_int_header(headers, "x-ratelimit-limit-requests"),
                requests_remaining=_int_header(headers, "x-ratelimit-remaining-requests"),
                requests_reset=headers.get("x-ratelimit-reset-requests"),
                tokens_limit=_int_header(headers, "x-ratelimit-limit-tokens")
            )

            results[provider_id] = "refreshed"

        except Exception as error:
            results[provider_id] = str(error)

    return {
        "status": "completed",
        "providers": results,
        "usage": get_daily_usage(),
        "turns": get_turn_usage()
    }


def _int_header(headers, name):
    try:
        value = headers.get(name)
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


@app.get("/api/google/calendar/status")
def google_calendar_connection_status():
    return google_calendar_status()


def _calendar_signin_cookie(state):
    from hashlib import sha256

    return "calendar_signin_" + sha256(state.encode()).hexdigest()


@app.get("/api/google/calendar/accounts/connect")
def connect_additional_calendar_account():
    from urllib.parse import parse_qs, urlsplit
    from google_integrations import start_additional_calendar_oauth

    url = start_additional_calendar_oauth()
    state = parse_qs(urlsplit(url).query)["state"][0]
    response = RedirectResponse(url, status_code=302)
    response.set_cookie(
        _calendar_signin_cookie(state), state, max_age=900,
        path="/api/google/callback", httponly=True, samesite="lax",
    )
    return response


@app.get("/api/google/connect")
def google_calendar_connect():
    try:
        return RedirectResponse(start_google_oauth(), status_code=302)
    except Exception as error:
        raise HTTPException(status_code=400, detail=str(error))


@app.get("/api/google/callback")
def google_calendar_callback(request: Request):
    if request.query_params.get("error"):
        return HTMLResponse(
            "<h2>Google Calendar connection cancelled or denied.</h2>",
            status_code=400,
        )

    try:
        from google_integrations import _calendar_signin_path, finish_additional_calendar_oauth

        state = request.query_params.get("state")
        if state and _calendar_signin_path(state).is_file():
            cookie = _calendar_signin_cookie(state)
            if request.cookies.get(cookie) != state:
                return HTMLResponse(
                    "<h2>Open Add Calendar Account again in this browser.</h2>",
                    status_code=400,
                )
            finish_additional_calendar_oauth(str(request.url), state)
            response = HTMLResponse(
                "<h2>Additional calendar account connected</h2>"
                "<p>You can close this tab and return to My AI Agent.</p>"
            )
            response.delete_cookie(cookie, path="/api/google/callback")
            return response

        finish_google_oauth(str(request.url), state)
        return HTMLResponse("""
            <html><body style="font-family:system-ui;max-width:600px;margin:80px auto">
            <h2>Google account connected</h2>
            <p>You can close this tab and return to My AI Agent.</p>
            </body></html>
        """)
    except Exception as error:
        return HTMLResponse(
            "<h2>Google connection failed</h2><p>Start sign-in again and grant the requested permissions.</p>",
            status_code=400,
        )


@app.post("/api/google/calendar/approve")
def google_calendar_approve_event(body: dict):
    pending_ids = body.get("pending_ids")
    if pending_ids is None:
        pending_id = str(body.get("pending_id", "")).strip()
        pending_ids = [pending_id] if pending_id else []

    approved = body.get("approved")

    if (
        not isinstance(pending_ids, list)
        or not pending_ids
        or not all(isinstance(item, str) and item.strip() for item in pending_ids)
        or len(pending_ids) > 50
        or len(set(pending_ids)) != len(pending_ids)
        or not isinstance(approved, bool)
    ):
        raise HTTPException(
            status_code=422,
            detail="Pending event IDs and an approval decision are required.",
        )

    if not approved:
        run_ids = []
        for pending_id in pending_ids:
            try:
                pending = get_pending_calendar_event(pending_id)
                run_ids.append(pending.get("run_id"))
            except ValueError:
                continue
        declined = sum(
            1 for pending_id in pending_ids
            if discard_pending_calendar_event(pending_id)
        )
        if declined == 0:
            raise HTTPException(
                status_code=404,
                detail="This proposal has expired or was already handled.",
            )
        record_execution_approval(
            run_ids,
            detail="Calendar proposal declined; no changes were made",
        )
        return {
            "success": True,
            "approved": False,
            "declined": declined,
            "message": f"{declined} calendar change(s) declined.",
        }

    supplied_times = body.get("times", [])
    if supplied_times is not None and (
        not isinstance(supplied_times, list) or len(supplied_times) != len(pending_ids)
    ):
        raise HTTPException(status_code=422, detail="Calendar time entries must match the pending proposals.")

    if supplied_times:
        for pending_id, time_entry in zip(pending_ids, supplied_times):
            if not isinstance(time_entry, dict):
                raise HTTPException(status_code=422, detail="Invalid calendar time entry.")
            if not any(
                key in time_entry
                for key in (
                    "start_time", "end_time", "start_date", "end_date",
                    "summary", "description", "location", "recurrence"
                )
            ):
                continue

            try:
                update_pending_calendar_event_times(
                    pending_id,
                    time_entry.get("start_time", ""),
                    time_entry.get("end_time", ""),
                    time_entry.get("start_date", ""),
                    time_entry.get("end_date", ""),
                    summary=time_entry.get("summary"),
                    description=time_entry.get("description"),
                    location=time_entry.get("location"),
                    recurrence=time_entry.get("recurrence"),
                )
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error))

    results = []
    run_ids = []

    for pending_id in pending_ids:
        try:
            pending = get_pending_calendar_event(pending_id)
            run_ids.append(pending.get("run_id"))
            proposal = pending["proposal"]
            action = proposal["action"]
            event_id = proposal.get("event_id", "")
            event_data = proposal.get("event", {})

            if action == "create":
                event = create_calendar_event(
                    summary=event_data["summary"],
                    start_time=event_data.get("start", {}).get("dateTime", ""),
                    end_time=event_data.get("end", {}).get("dateTime", ""),
                    start=event_data.get("start"),
                    end=event_data.get("end"),
                    recurrence=event_data.get("recurrence"),
                    location=event_data.get("location", ""),
                    description=event_data.get("description", ""),
                )
                results.append({
                    "success": True,
                    "action": action,
                    "event_id": event.get("id"),
                    "html_link": event.get("htmlLink"),
                    "summary": event.get("summary"),
                })

            elif action == "update":
                original_event = get_calendar_event(event_id)
                original_is_all_day = calendar_event_is_all_day(original_event)
                proposed_is_all_day = calendar_event_is_all_day({**original_event, **event_data})
                is_type_conversion = original_is_all_day != proposed_is_all_day

                if is_type_conversion:
                    # Google Calendar does not reliably support converting
                    # between all-day and timed events through PATCH.
                    # Create the replacement first so a failed insert never
                    # destroys the original event.
                    replacement_fields = {**original_event, **event_data}
                    replacement = create_calendar_event(
                        summary=replacement_fields.get("summary", ""),
                        start=event_data.get("start"),
                        end=event_data.get("end"),
                        recurrence=replacement_fields.get("recurrence"),
                        location=replacement_fields.get("location", ""),
                        description=replacement_fields.get("description", ""),
                    )

                    try:
                        delete_calendar_event(event_id)
                    except Exception as delete_error:
                        try:
                            delete_calendar_event(replacement["id"])
                        except Exception as rollback_error:
                            raise RuntimeError(
                                "Replacement event was created, but the original "
                                "could not be deleted and rollback also failed. "
                                f"Original deletion error: {delete_error}. "
                                f"Rollback error: {rollback_error}. "
                                f"Replacement event ID: {replacement.get('id')}"
                            ) from delete_error
                        raise

                    event = replacement
                    result_action = "replace"
                else:
                    event = update_calendar_event(event_id, event_data)
                    result_action = action

                results.append({
                    "success": True,
                    "action": result_action,
                    "event_id": event.get("id"),
                    "html_link": event.get("htmlLink"),
                    "summary": event.get("summary"),
                })

            elif action == "delete":
                delete_calendar_event(event_id)
                results.append({
                    "success": True,
                    "action": action,
                    "event_id": event_id,
                    "summary": event_data.get("summary", ""),
                })

            else:
                raise ValueError("Unsupported calendar action.")

            discard_pending_calendar_event(pending_id)

        except Exception as error:
            results.append({
                "success": False,
                "error": str(error),
                "pending_id": pending_id,
            })

    succeeded = sum(1 for item in results if item["success"])
    record_execution_approval(
        run_ids,
        failed=succeeded != len(results),
        detail=(
            "Calendar changes approved and completed"
            if succeeded == len(results)
            else "Calendar approval finished with one or more failures"
        ),
    )
    return {
        "success": succeeded == len(results),
        "approved": True,
        "succeeded": succeeded,
        "failed": len(results) - succeeded,
        "results": results,
    }


@app.get("/api/google/gmail/status")
def google_gmail_connection_status():
    return google_gmail_status()


@app.get("/api/google/gmail/attachments")
def google_gmail_available_attachments():
    root = (Path.home() / "Documents" / "My AI Agent").resolve()
    allowed = {".xlsx", ".xls", ".csv", ".pdf", ".docx", ".doc", ".pptx", ".txt", ".md", ".html", ".png", ".jpg", ".jpeg", ".webp"}
    items = []
    for directory, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = [name for name in dirnames if not name.startswith(".") and not (Path(directory) / name).is_symlink()]
        for filename in filenames:
            target = Path(directory) / filename
            try:
                if target.is_symlink() or target.suffix.lower() not in allowed:
                    continue
                resolved = target.resolve()
                if not resolved.is_relative_to(root) or not resolved.is_file():
                    continue
                size = resolved.stat().st_size
                if size <= 20 * 1024 * 1024:
                    items.append({
                        "name": resolved.name,
                        "path": resolved.relative_to(root).as_posix(),
                        "size": size,
                    })
            except OSError:
                continue
    items.sort(key=lambda item: item["path"].lower())
    return {"items": items}


@app.post("/api/google/tasks/approve")
def google_tasks_approve(body: dict):
    from google_integrations import execute_approved_google_task
    from task_approval import UnavailableTaskProposal, consume_task_proposal

    pending_id = body.get("pending_id")
    approved = body.get("approved")
    if (
        set(body) != {"pending_id", "approved"}
        or not isinstance(pending_id, str)
        or not pending_id.strip()
        or not isinstance(approved, bool)
    ):
        raise HTTPException(status_code=422, detail="Provide a pending ID and approval decision.")

    try:
        proposal = consume_task_proposal(pending_id)
    except UnavailableTaskProposal as error:
        raise HTTPException(status_code=409, detail=str(error)) from error

    if not approved:
        record_execution_approval(
            [proposal.get("_run_id")],
            detail="Google Task proposal declined; no change was made",
        )
        return {"status": "declined"}

    try:
        execute_approved_google_task(
            action=proposal["action"],
            task_list_id=proposal["task_list_id"],
            task_id=proposal.get("task_id"),
            changes=proposal.get("changes"),
        )
        record_execution_approval(
            [proposal.get("_run_id")],
            detail="Approved Google Task change completed",
        )
    except (ValueError, RuntimeError) as error:
        record_execution_approval(
            [proposal.get("_run_id")],
            failed=True,
            detail="Approved Google Task change failed",
        )
        raise HTTPException(status_code=400, detail=str(error)) from error
    except Exception as error:
        record_execution_approval(
            [proposal.get("_run_id")],
            failed=True,
            detail="Approved Google Task change failed",
        )
        raise HTTPException(
            status_code=502,
            detail="Could not confirm the Google Tasks change. Check the task list before retrying.",
        ) from error
    return {"status": "completed", "action": proposal["action"]}


@app.post("/api/google/gmail/approve")
def google_gmail_approve_message(body: dict):
    pending_id = str(body.get("pending_id", "")).strip()
    approved = body.get("approved")

    if not pending_id or not isinstance(approved, bool):
        raise HTTPException(status_code=422, detail="A pending email ID and approval decision are required.")

    if not approved:
        try:
            pending = get_pending_gmail_message(pending_id)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error))
        if not discard_pending_gmail_message(pending_id):
            raise HTTPException(status_code=404, detail="This email proposal has expired or was already handled.")
        record_execution_approval(
            [pending.get("run_id")],
            detail="Email draft declined; no email was sent",
        )
        return {"success": True, "approved": False, "message": "Email declined."}

    try:
        pending = consume_pending_gmail_message(pending_id)
        message = pending["message"]
        edits = body.get("message")
        if edits is not None:
            if not isinstance(edits, dict):
                raise ValueError("Edited email details must be an object.")
            for field in ("to", "cc", "bcc", "reply_to", "subject", "body"):
                if field in edits:
                    message[field] = str(edits[field] or "").strip() if field != "body" else str(edits[field] or "")
            if "attachments" in edits:
                message["attachments"] = validate_attachments(edits["attachments"])

        message["attachments"] = validate_attachments(message.get("attachments", []))
        if not message["to"] or not message["subject"] or not message["body"].strip():
            raise ValueError("To, Subject, and Body are required.")
        if len(message["to"]) > 2000 or len(message["cc"]) > 2000 or len(message["bcc"]) > 2000:
            raise ValueError("Recipient fields are too long.")
        if len(message["subject"]) > 998 or len(message["body"]) > 50000:
            raise ValueError("The email exceeds the allowed size.")

        result = send_gmail_message(**message)
        record_execution_approval(
            [pending.get("run_id")],
            detail="Approved email sent successfully",
        )
        return {
            "success": True,
            "approved": True,
            "message_id": result.get("id", ""),
            "thread_id": result.get("threadId", ""),
            "recipient": message["to"],
            "subject": message["subject"],
            "attachment_count": len(message["attachments"]),
        }
    except Exception as error:
        try:
            record_execution_approval(
                [pending.get("run_id")],
                failed=True,
                detail="Approved email could not be sent",
            )
        except Exception:
            pass
        raise HTTPException(status_code=400, detail=str(error))

@app.post("/api/google/calendar/disconnect")
def google_calendar_disconnect():
    disconnect_google_calendar()
    return {"connected": False}

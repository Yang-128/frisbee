"""Local, explicit opt-in coding screen; never register terminal tools in ordinary chat."""
import copy
import hashlib
import hmac
import json
import os
import re
import threading
import time
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, SecretStr, ValidationError

from coding_agent import MODEL
from coding_chain import catalog, run_chain, SUPPORTED, MAX_STAGES
from coding_checkpoints import CheckpointStore, latest_verification
from external_development import export_prompt, import_response, saved_patch, snapshot_version
from runtime import RESOURCE_DIR
from terminal_runner import CodingError, CodingCancelled, committed_source
from github_coding import connect_github, disconnect_github, github_status, fetch_issue as github_fetch_issue
from workplace_memory import search_project_memory
from github_coding import (publish_snapshot, open_pull_request, list_branches as github_list_branches,
                           read_pull_request as github_read_pull_request, remote_source, github_connected)

router = APIRouter()
LOCK = threading.Lock()
RUNS = {}
PUBLISHED = {}
AUTHORIZATIONS = {}
CONSENT_INDEX = {}
MAX_AUTHORIZATIONS = 512
AUTHORIZATION_TTL_SECONDS = 900
MAX_RUNS = 5


def local_request(request, *, token=True):
    if (not request.client or request.client.host not in {"127.0.0.1", "::1"}
            or request.url.hostname not in {"localhost", "127.0.0.1", "::1"}):
        raise HTTPException(403, "Coding mode is available on the local computer only.")
    if not token:
        return
    secret = os.getenv("MY_AI_AGENT_CODING_TOKEN", "")
    supplied = request.headers.get("x-coding-token", "")
    if len(secret) < 24 or not hmac.compare_digest(secret.encode(), supplied.encode()):
        raise HTTPException(403, "Start the local coding server and enter its session token.")
    if request.method != "GET":
        origin = request.headers.get("origin", "")
        if (origin != f"{request.url.scheme}://{request.url.netloc}"
                or urlsplit(origin).hostname != request.url.hostname):
            raise HTTPException(403, "Same-origin coding requests only.")


class ModelSelection(BaseModel):
    provider: str = Field(min_length=1, max_length=32)
    model: str = Field(min_length=1, max_length=200)


class StartFields(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    models: list[ModelSelection] = Field(default_factory=list, max_length=MAX_STAGES)
    checkpoint_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    use_github_source: bool = True
    include_workplace_memory: bool = False
    paid_approved: bool = False
    paid_budget_usd: float = Field(default=0, ge=0, le=25)


class StartApprovalRequest(StartFields):
    approved: bool = False
    consent_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class StartRequest(StartFields):
    authorization_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class GitHubConnectRequest(BaseModel):
    token: SecretStr


class PublishApprovalRequest(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    checkpoint_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    approved: bool = False
    consent_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class PublishRequest(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    checkpoint_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    authorization_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class PullRequestApprovalRequest(PublishApprovalRequest):
    summary: str = Field(default="", max_length=5000)


class PullRequestRequest(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    checkpoint_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    summary: str = Field(default="", max_length=5000)
    authorization_id: str = Field(pattern=r"^[a-f0-9]{32}$")


class MemorySearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=240)
    issue: int | None = Field(default=None, ge=1, le=1_000_000)


class ExternalExportRequest(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    checkpoint_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    paths: list[str] | None = Field(default=None, max_length=30)
    focus: str = Field(default="", max_length=2000)
    profile: str = Field(default="compact", max_length=32)
    work_scope: str = Field(default="feature", max_length=16)
    approved: bool = False


class ExternalImportRequest(BaseModel):
    issue: int = Field(ge=1, le=1_000_000)
    checkpoint_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    response: str = Field(min_length=1, max_length=450_000)
    provider: str = Field(min_length=1, max_length=60)
    approved: bool = False



def _fingerprint(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _prune_authorizations():
    now = time.time()
    expired = [
        identifier for identifier, record in AUTHORIZATIONS.items()
        if record["status"] == "issued" and now - record["created_at"] > AUTHORIZATION_TTL_SECONDS
    ]
    for identifier in expired:
        record = AUTHORIZATIONS.pop(identifier, None)
        if record:
            CONSENT_INDEX.pop((record["operation"], record["consent_id"]), None)
    while len(AUTHORIZATIONS) >= MAX_AUTHORIZATIONS:
        candidates = [
            identifier for identifier, record in AUTHORIZATIONS.items()
            if record["status"] != "processing"
        ]
        if not candidates:
            raise HTTPException(503, "The local authorization store is busy. Retry after the active operation finishes.")
        oldest = min(candidates, key=lambda identifier: AUTHORIZATIONS[identifier]["created_at"])
        record = AUTHORIZATIONS.pop(oldest)
        CONSENT_INDEX.pop((record["operation"], record["consent_id"]), None)


def _issue_authorization(operation, consent_id, parameters_fingerprint, state_fingerprint, *, data=None):
    consent_key = (operation, consent_id)
    existing_id = CONSENT_INDEX.get(consent_key)
    if existing_id:
        existing = AUTHORIZATIONS.get(existing_id)
        if (existing and existing["parameters_fingerprint"] == parameters_fingerprint
                and existing["state_fingerprint"] == state_fingerprint):
            return existing_id
        raise HTTPException(409, "This consent request was already bound to different parameters or source state.")
    _prune_authorizations()
    authorization_id = uuid.uuid4().hex
    AUTHORIZATIONS[authorization_id] = {
        "operation": operation, "consent_id": consent_id,
        "parameters_fingerprint": parameters_fingerprint,
        "state_fingerprint": state_fingerprint,
        "status": "issued", "created_at": time.time(),
        "data": data or {}, "result": None, "error": None,
    }
    CONSENT_INDEX[consent_key] = authorization_id
    return authorization_id


def _authorization_for(operation, authorization_id, parameters_fingerprint):
    record = AUTHORIZATIONS.get(authorization_id)
    if not record or record["operation"] != operation:
        raise HTTPException(409, "This operation authorization is missing, expired or belongs to another operation.")
    if record["parameters_fingerprint"] != parameters_fingerprint:
        raise HTTPException(409, "The request does not match the operation parameters that were approved.")
    if record["status"] == "completed":
        return record
    if record["status"] == "failed":
        error = record.get("error") or {"status_code": 409, "detail": "The authorized operation did not complete."}
        raise HTTPException(error["status_code"], error["detail"])
    if record["status"] == "processing":
        raise HTTPException(409, "This authorized operation is already in progress.")
    if time.time() - record["created_at"] > AUTHORIZATION_TTL_SECONDS:
        detail = "This operation authorization expired. Review and approve the operation again."
        record["status"] = "failed"
        record["error"] = {"status_code": 409, "detail": detail}
        raise HTTPException(409, detail)
    return record


def _claim_authorization(record):
    if record["status"] != "issued":
        raise HTTPException(409, "This operation authorization has already been consumed.")
    record["status"] = "processing"


def _complete_authorization(record, result):
    record["result"] = copy.deepcopy(result)
    record["status"] = "completed"


def _fail_authorization(record, status_code, detail):
    record["status"] = "failed"
    record["error"] = {"status_code": status_code, "detail": str(detail)[:500]}


def _start_parameters(body):
    return {
        "issue": body.issue,
        "models": [item.model_dump() for item in body.models],
        "checkpoint_id": body.checkpoint_id,
        "use_github_source": body.use_github_source,
        "include_workplace_memory": body.include_workplace_memory,
        "paid_approved": body.paid_approved,
        "paid_budget_usd": body.paid_budget_usd,
    }


def _validate_start(body):
    models = [item.model_dump() for item in body.models]
    if any(item["provider"] not in SUPPORTED for item in models):
        raise HTTPException(422, "Unsupported coding provider.")
    from providers import is_paid_coding_only_model
    hydrogen = [item for item in models if is_paid_coding_only_model(item["model"])]
    if any(item["provider"] != "gemini" or item["model"] != "gemini-4-hydrogen" for item in hydrogen):
        raise HTTPException(422, "Gemini 4 Hydrogen is available only through the dedicated Gemini paid coding route.")
    if hydrogen and (not body.paid_approved or not 0.01 <= body.paid_budget_usd <= 25):
        raise HTTPException(422, "Gemini 4 Hydrogen requires explicit paid-use approval and a per-run budget between $0.01 and $25.")
    if len({(item["provider"], item["model"]) for item in models}) != len(models):
        raise HTTPException(422, "Choose distinct models.")
    return models


def _start_snapshot(body):
    source_kind = "github" if body.use_github_source and github_connected() else "local"
    source_reader = remote_source if source_kind == "github" else committed_source
    revision, files = source_reader()
    checkpoint = None
    if body.checkpoint_id:
        checkpoint = CheckpointStore().read(body.checkpoint_id)
        if (checkpoint.get("id") != body.checkpoint_id or checkpoint.get("issue") != body.issue
                or checkpoint.get("revision") != revision):
            raise CodingError("Checkpoint issue or base commit does not match the approved source snapshot.")
    state = {
        "source_kind": source_kind, "source_revision": revision,
        "source_version": snapshot_version(files),
        "checkpoint_workspace_version": snapshot_version(checkpoint["files"]) if checkpoint else None,
        "checkpoint_history_version": _fingerprint(checkpoint["history"]) if checkpoint else None,
    }
    return state, (revision, copy.deepcopy(files)), copy.deepcopy(checkpoint)


def _start_state_fingerprint(body, state):
    return _fingerprint({"operation": "coding.start", "parameters": _start_parameters(body), "source": state})


def _publish_parameters(body):
    return {"issue": body.issue, "checkpoint_id": body.checkpoint_id}


def _publish_state_fingerprint(issue, checkpoint_id, record):
    return _fingerprint({
        "operation": "github.publish", "issue": issue, "checkpoint_id": checkpoint_id,
        "source_revision": record["revision"], "base_sha": record["revision"],
        "workspace_version": snapshot_version(record["files"]),
        "verification": latest_verification(record["history"]),
    })


def _publication_identity(publication):
    return _fingerprint({
        "issue": publication.get("issue"), "checkpoint_id": publication.get("checkpoint_id"),
        "source_revision": publication.get("source_revision"), "base_sha": publication.get("base_sha"),
        "workspace_version": publication.get("workspace_version"), "verification": publication.get("verification"),
        "branch": publication.get("branch"), "commit_sha": publication.get("commit_sha"),
    })


def _current_publication(issue, checkpoint_id):
    publication = PUBLISHED.get(checkpoint_id)
    if (not publication or publication.get("checkpoint_id") != checkpoint_id
            or publication.get("issue") != issue):
        raise HTTPException(409, "Publish and review a GitHub branch before opening its pull request.")
    try:
        record = CheckpointStore().read(checkpoint_id)
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc
    if (record.get("id") != checkpoint_id or record.get("issue") != issue
            or record.get("revision") != publication.get("source_revision")
            or record.get("revision") != publication.get("base_sha")
            or snapshot_version(record["files"]) != publication.get("workspace_version")
            or latest_verification(record["history"]) != publication.get("verification")):
        raise HTTPException(409, "The checkpoint changed after publication. Publish and review its current snapshot again.")
    branch_pattern = rf"agent/issue-{issue}-[a-f0-9]{{8,16}}"
    if not isinstance(publication.get("branch"), str) or not re.fullmatch(branch_pattern, publication["branch"]):
        raise HTTPException(409, "The published branch is not associated with this issue.")
    identity = publication.get("publication_id") or _publication_identity(publication)
    return publication, record, identity


def external_operation(request, approved, operation):
    local_request(request)
    if not approved:
        raise HTTPException(422, "Explicit external development approval required.")
    with LOCK:
        if any(run["status"] == "running" for run in RUNS.values()):
            raise HTTPException(409, "Stop the active API coding run first.")
        try:
            return operation()
        except CodingError as exc:
            raise HTTPException(422, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(500, f"External development failed ({type(exc).__name__}). Reload saved sessions.") from exc


@router.post("/api/coding/external/export")
def external_export(request: Request, body: ExternalExportRequest):
    return external_operation(request, body.approved,
        lambda: export_prompt(body.issue, body.checkpoint_id, body.paths, focus=body.focus, profile=body.profile, work_scope=body.work_scope))


@router.post("/api/coding/external/import")
def external_import(request: Request, body: ExternalImportRequest):
    return external_operation(request, body.approved,
        lambda: import_response(body.issue, body.checkpoint_id, body.response, body.provider))


@router.get("/coding")
def coding_page(request: Request):
    local_request(request, token=False)
    return FileResponse(RESOURCE_DIR / "static" / "coding.html", headers={
        "Cache-Control": "no-store",
        "Content-Security-Policy": "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'",
        "Referrer-Policy": "no-referrer",
    })


def run_worker(
    run_id, number, stop, models, checkpoint_id,
    use_github_source=True, include_workplace_memory=False,
    paid_approved=False, paid_budget_usd=0,
    source_snapshot=None, authorized_checkpoint=None, authorized_checkpoint_version=None,
):
    def emit(kind, payload):
        with LOCK:
            run = RUNS[run_id]
            run["events"].append({"kind": kind, "data": payload})
            if len(run["events"]) > 180:
                run["events"] = run["events"][-180:]

    try:
        result = run_chain(number, stop, emit, selections=models, checkpoint_id=checkpoint_id,
                           use_github_source=use_github_source,
                           include_workplace_memory=include_workplace_memory,
                           paid_approved=paid_approved, paid_budget_usd=paid_budget_usd,
                           source=(lambda: source_snapshot) if source_snapshot is not None else None,
                           authorized_checkpoint=authorized_checkpoint,
                           authorized_checkpoint_version=authorized_checkpoint_version)
    except CodingCancelled:
        result = {"status": "cancelled", "message": "Coding run cancelled; no patch applied."}
    except CodingError as exc:
        result = {"status": "error", "message": str(exc)}
    except Exception as exc:
        # Never return raw SDK exceptions (may contain request data or credentials).
        result = {"status": "error", "message": f"Coding run failed ({type(exc).__name__}). "
                  "Check Docker setup, configured provider account, API availability and quota."}
    # Preserve the latest saved checkpoint after cancellation or failure.
    with LOCK:
        checkpoint_id = next((
            event["data"].get("id")
            for event in reversed(RUNS[run_id]["events"])
            if event.get("kind") == "checkpoint"
            and isinstance(event.get("data"), dict)
            and isinstance(event["data"].get("id"), str)
        ), None)
    if checkpoint_id:
        try:
            CheckpointStore().read(checkpoint_id)
        except CodingError:
            pass
        else:
            result["checkpoint_id"] = checkpoint_id

    with LOCK:
        RUNS[run_id]["result"] = result
        RUNS[run_id]["status"] = result["status"]


@router.get("/api/coding/github/status")
def github_connection_status(request: Request):
    local_request(request)
    try:
        return github_status()
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/coding/github/connect")
async def github_connection_create(request: Request):
    local_request(request)
    try:
        payload = await request.json()
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(422, "Invalid GitHub connection request.") from None
    try:
        body = GitHubConnectRequest.model_validate(payload)
    except ValidationError:
        # Pydantic validation details include raw invalid input; never serialize them.
        raise HTTPException(422, "Invalid GitHub connection request.") from None
    token = body.token.get_secret_value()
    if not 20 <= len(token) <= 512:
        raise HTTPException(422, "GitHub token must be between 20 and 512 characters.")
    try:
        return connect_github(token)
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/api/coding/github/connect")
def github_connection_delete(request: Request):
    local_request(request)
    try:
        return disconnect_github()
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/coding/github/issues/{number}")
def github_issue(request: Request, number: int):
    local_request(request)
    try:
        return github_fetch_issue(number)
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/coding/workplace-memory/search")
def workplace_memory_search(request: Request, body: MemorySearchRequest):
    local_request(request)
    try:
        return search_project_memory(body.query, issue_number=body.issue)
    except (CodingError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/coding/github/branches")
def github_branches(request: Request):
    local_request(request)
    try:
        return {"branches": github_list_branches()}
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.get("/api/coding/github/pull-requests/{number}")
def github_pull_request(request: Request, number: int):
    local_request(request)
    try:
        return github_read_pull_request(number)
    except CodingError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.post("/api/coding/github/publish/authorize")
def authorize_github_publish(request: Request, body: PublishApprovalRequest):
    local_request(request)
    if not body.approved:
        raise HTTPException(422, "Explicit approval to publish a new GitHub branch and commit is required.")
    with LOCK:
        if any(run["status"] == "running" for run in RUNS.values()):
            raise HTTPException(409, "Wait for the active coding run to finish before publishing.")
        try:
            record = CheckpointStore().read(body.checkpoint_id)
            if record.get("id") != body.checkpoint_id or record.get("issue") != body.issue:
                raise CodingError("Checkpoint issue does not match the requested GitHub issue.")
            state_fingerprint = _publish_state_fingerprint(body.issue, body.checkpoint_id, record)
        except CodingError as exc:
            raise HTTPException(422, str(exc)) from exc
        authorization_id = _issue_authorization(
            "github.publish", body.consent_id, _fingerprint(_publish_parameters(body)),
            state_fingerprint,
        )
        return {"authorization_id": authorization_id}


@router.post("/api/coding/github/publish")
def github_publish(request: Request, body: PublishRequest):
    local_request(request)
    with LOCK:
        authorization = _authorization_for(
            "github.publish", body.authorization_id, _fingerprint(_publish_parameters(body)),
        )
        if authorization["status"] == "completed":
            return copy.deepcopy(authorization["result"])
        if any(run["status"] == "running" for run in RUNS.values()):
            raise HTTPException(409, "Wait for the active coding run to finish before publishing.")
        try:
            record = CheckpointStore().read(body.checkpoint_id)
            if record.get("id") != body.checkpoint_id or record.get("issue") != body.issue:
                raise CodingError("Checkpoint issue does not match the requested GitHub issue.")
            state_fingerprint = _publish_state_fingerprint(body.issue, body.checkpoint_id, record)
        except CodingError as exc:
            _fail_authorization(authorization, 422, str(exc))
            raise HTTPException(422, str(exc)) from exc
        if state_fingerprint != authorization["state_fingerprint"]:
            detail = "The approved checkpoint or workspace snapshot changed. Review and approve the current snapshot again."
            _fail_authorization(authorization, 409, detail)
            raise HTTPException(409, detail)
        _claim_authorization(authorization)
        try:
            current = PUBLISHED.get(body.checkpoint_id)
            if current and current.get("publication_id") == state_fingerprint:
                result = copy.deepcopy(current["publish_result"])
            else:
                verification = latest_verification(record["history"])
                publication = publish_snapshot(body.issue, record["revision"], record["files"])
                result = {**publication, "checkpoint_id": body.checkpoint_id,
                          "issue": body.issue, "verification": dict(verification)}
                server_record = {
                    **publication, "checkpoint_id": body.checkpoint_id, "issue": body.issue,
                    "source_revision": record["revision"], "workspace_version": snapshot_version(record["files"]),
                    "verification": dict(verification), "publication_id": state_fingerprint,
                    "publish_result": copy.deepcopy(result),
                    "pull_request_result": copy.deepcopy(current.get("pull_request_result"))
                        if current and current.get("publication_id") == state_fingerprint else None,
                }
                PUBLISHED[body.checkpoint_id] = server_record
            _complete_authorization(authorization, result)
            return result
        except CodingError as exc:
            _fail_authorization(authorization, 422, str(exc))
            raise HTTPException(422, str(exc)) from exc
        except Exception:
            _fail_authorization(authorization, 500, "GitHub publication could not be completed.")
            raise HTTPException(500, "GitHub publication could not be completed.") from None


@router.post("/api/coding/github/pull-request/authorize")
def authorize_github_pr(request: Request, body: PullRequestApprovalRequest):
    local_request(request)
    if not body.approved:
        raise HTTPException(422, "Explicit separate approval to open a draft pull request is required.")
    with LOCK:
        if any(run.get("status") == "running" for run in RUNS.values()):
            raise HTTPException(409, "Stop the active API coding run before opening a draft pull request.")
        publication, _record, publication_id = _current_publication(body.issue, body.checkpoint_id)
        state_fingerprint = _fingerprint({
            "operation": "github.pull_request", "issue": body.issue,
            "checkpoint_id": body.checkpoint_id, "publication_id": publication_id,
            "branch": publication.get("branch"), "commit_sha": publication.get("commit_sha"),
            "base_sha": publication.get("base_sha"), "source_revision": publication.get("source_revision"),
            "workspace_version": publication.get("workspace_version"),
            "verification": publication.get("verification"),
        })
        parameters_fingerprint = _fingerprint({
            "issue": body.issue, "checkpoint_id": body.checkpoint_id, "summary": body.summary,
        })
        authorization_id = _issue_authorization(
            "github.pull_request", body.consent_id, parameters_fingerprint, state_fingerprint,
        )
        return {"authorization_id": authorization_id}


@router.post("/api/coding/github/pull-request")
def github_create_pr(request: Request, body: PullRequestRequest):
    local_request(request)
    with LOCK:
        parameters_fingerprint = _fingerprint({
            "issue": body.issue, "checkpoint_id": body.checkpoint_id, "summary": body.summary,
        })
        authorization = _authorization_for(
            "github.pull_request", body.authorization_id, parameters_fingerprint,
        )
        if authorization["status"] == "completed":
            return copy.deepcopy(authorization["result"])
        # The shared lock prevents a new run or publication from replacing the
        # checkpoint/publication between validation and the GitHub side effect.
        if any(run.get("status") == "running" for run in RUNS.values()):
            raise HTTPException(409, "Stop the active API coding run before opening a draft pull request.")
        publication, _record, publication_id = _current_publication(body.issue, body.checkpoint_id)
        state_fingerprint = _fingerprint({
            "operation": "github.pull_request", "issue": body.issue,
            "checkpoint_id": body.checkpoint_id, "publication_id": publication_id,
            "branch": publication.get("branch"), "commit_sha": publication.get("commit_sha"),
            "base_sha": publication.get("base_sha"), "source_revision": publication.get("source_revision"),
            "workspace_version": publication.get("workspace_version"),
            "verification": publication.get("verification"),
        })
        if state_fingerprint != authorization["state_fingerprint"]:
            detail = "The approved publication was replaced or changed. Review and approve the current branch again."
            _fail_authorization(authorization, 409, detail)
            raise HTTPException(409, detail)
        _claim_authorization(authorization)
        try:
            result = publication.get("pull_request_result")
            if result is None:
                result = open_pull_request(body.issue, publication, body.summary)
                publication["pull_request_result"] = copy.deepcopy(result)
            _complete_authorization(authorization, result)
            return result
        except CodingError as exc:
            _fail_authorization(authorization, 422, str(exc))
            raise HTTPException(422, str(exc)) from exc
        except Exception:
            _fail_authorization(authorization, 500, "Draft pull request creation could not be completed.")
            raise HTTPException(500, "Draft pull request creation could not be completed.") from None


@router.get("/api/coding/catalog")
def coding_catalog(request: Request):
    local_request(request)
    return catalog()


@router.get("/api/coding/checkpoints")
def coding_checkpoints(request: Request):
    local_request(request)
    return {"checkpoints": CheckpointStore().list()}


@router.get("/api/coding/checkpoints/{identifier}/patch")
def checkpoint_patch(request: Request, identifier: str):
    local_request(request)
    with LOCK:
        try:
            return saved_patch(identifier)
        except CodingError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.delete("/api/coding/checkpoints/{identifier}")
def delete_checkpoint(request: Request, identifier: str):
    local_request(request)
    with LOCK:
        if any(run["status"] == "running" for run in RUNS.values()):
            raise HTTPException(409, "Stop the active coding run first.")
        try:
            CheckpointStore().delete(identifier)
        except CodingError as exc:
            raise HTTPException(422, str(exc)) from exc
    return {"deleted": True}


@router.post("/api/coding/start/authorize")
def authorize_start(request: Request, body: StartApprovalRequest):
    local_request(request)
    if not body.approved:
        raise HTTPException(422, "Explicit source-sharing and coding approval required.")
    _validate_start(body)
    with LOCK:
        try:
            state, source_snapshot, checkpoint = _start_snapshot(body)
        except CodingError as exc:
            raise HTTPException(422, str(exc)) from exc
        authorization_id = _issue_authorization(
            "coding.start", body.consent_id, _fingerprint(_start_parameters(body)),
            _start_state_fingerprint(body, state),
            data={
                "source_snapshot": source_snapshot,
                "checkpoint": checkpoint,
                "checkpoint_workspace_version": state["checkpoint_workspace_version"],
            },
        )
        return {"authorization_id": authorization_id}


@router.post("/api/coding/start")
def start(request: Request, body: StartRequest):
    local_request(request)
    models = _validate_start(body)
    with LOCK:
        parameters_fingerprint = _fingerprint(_start_parameters(body))
        authorization = _authorization_for("coding.start", body.authorization_id, parameters_fingerprint)
        if authorization["status"] == "completed":
            return copy.deepcopy(authorization["result"])
        if any(run["status"] == "running" for run in RUNS.values()):
            raise HTTPException(409, "A coding run is already active.")
        try:
            state, _source_snapshot, _checkpoint = _start_snapshot(body)
        except CodingError as exc:
            _fail_authorization(authorization, 422, str(exc))
            raise HTTPException(422, str(exc)) from exc
        if _start_state_fingerprint(body, state) != authorization["state_fingerprint"]:
            detail = "The approved source or checkpoint snapshot changed. Review and approve the current state again."
            _fail_authorization(authorization, 409, detail)
            raise HTTPException(409, detail)
        _claim_authorization(authorization)
        run_id = uuid.uuid4().hex
        initial_events = []
        if body.use_github_source and state["source_kind"] != "github":
            initial_events.append({
                "kind": "status",
                "data": {"message": "GitHub is not connected; using the local committed source snapshot."},
            })
        RUNS[run_id] = {
            "status": "running", "issue": body.issue, "events": initial_events,
            "stop": threading.Event(), "result": None,
        }
        data = authorization["data"]
        worker = threading.Thread(
            target=run_worker,
            args=(run_id, body.issue, RUNS[run_id]["stop"], models, body.checkpoint_id,
                  body.use_github_source, body.include_workplace_memory,
                  body.paid_approved, body.paid_budget_usd,
                  data["source_snapshot"], data.get("checkpoint"),
                  data.get("checkpoint_workspace_version")),
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            RUNS.pop(run_id, None)
            _fail_authorization(authorization, 500, "The authorized coding run could not be started.")
            raise HTTPException(500, "The authorized coding run could not be started.") from None
        result = {"run_id": run_id, "model": models[0]["model"] if models else MODEL}
        _complete_authorization(authorization, result)
        return result


@router.get("/api/coding/{run_id}")
def get_run(request: Request, run_id: str):
    local_request(request)
    with LOCK:
        run = RUNS.get(run_id)
        if not run:
            raise HTTPException(404, "Coding run not found.")
        return {k: v for k, v in run.items() if k != "stop"}


@router.post("/api/coding/{run_id}/stop")
def stop_run(request: Request, run_id: str):
    local_request(request)
    with LOCK:
        run = RUNS.get(run_id)
        if not run:
            raise HTTPException(404, "Coding run not found.")
        run["stop"].set()
        return {"cancellation_requested": True}

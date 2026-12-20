"""Policy-gated Gemini 4 Hydrogen Standard Free Tier developer adapter.

Uses Google's official GenAI SDK and Interactions API. No paid inference, fallback,
server-side Code Execution, Search grounding or Maps grounding is enabled here.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx

MODEL_ID = "gemini-4-hydrogen"
API_KEYS_LOOKUP = "https://apikeys.googleapis.com/v2/keys:lookupKey"
RESOURCE_MANAGER = "https://cloudresourcemanager.googleapis.com/v3/projects/"
CLOUD_BILLING = "https://cloudbilling.googleapis.com/v1/projects/"
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"
CLOUD_SCOPES = (
    "https://www.googleapis.com/auth/cloud-platform.read-only",
    "https://www.googleapis.com/auth/cloud-billing.readonly",
)

# Bounded detectors, not comprehensive DLP. Explicit synthetic fixtures are excluded.
_SECRET_PATTERNS = tuple(re.compile(x, re.I | re.S) for x in (
    r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----[\r\n]+(?:(?:[A-Za-z0-9-]+: [^\r\n]*)[\r\n]+)*(?:[A-Za-z0-9+/=]{40,}[\r\n]+)+-----END (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----",
    r"-----BEGIN PGP (?:PRIVATE|SECRET) KEY BLOCK-----[\r\n]+(?:(?:[A-Za-z0-9-]+: [^\r\n]*)[\r\n]+)*[\r\n]*(?:[A-Za-z0-9+/=]{40,}[\r\n]+)+(?:=[A-Za-z0-9+/]{4}[\r\n]+)?-----END PGP (?:PRIVATE|SECRET) KEY BLOCK-----",
    r"\bAIza(?!SyDUMMY)[0-9A-Za-z_-]{30,}\b",
    r"\bGOCSPX-(?!dummy)[A-Za-z0-9_-]{12,}\b",
    r"\bsk-(?:live|test)-(?!abcdefghijklmnop)[A-Za-z0-9_-]{16,}\b",
    r"\bgh[pousr]_(?!abcdefghijklmnopqrstuvwxyz)(?![A-Za-z0-9_]*fixture)[A-Za-z0-9_]{20,}\b",
    r"\bgithub_pat_(?!abcdefghijklmno1234567890)(?![A-Za-z0-9_]*fixture)[A-Za-z0-9_]{20,}\b",
    r"\bAKIA(?!1234567890)[0-9A-Z]{16}\b",
    r"\bxox[baprs]-(?!1234567890-abcdefghijklmnop)[A-Za-z0-9-]{10,}\b",
    r"(?im)^\s*(?:api[_-]?key|client[_-]?secret|secret(?:[_-]?access)?[_-]?key|password|passwd|access[_-]?token|refresh[_-]?token|private[_-]?key)\s*[:=]\s*(?![\"']?(?:dummy|fixture|placeholder|example|test[_-]))\S+",
    r"\bBearer\s+(?!fixture|example|test_)[A-Za-z0-9._~+/-]{20,}",
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b",
))
_PERSONAL_PATTERNS = tuple(re.compile(x, re.I) for x in (
    r"\b[A-Z0-9._%+-]+@(?!example\.(?:com|org|net)|example\.test|localhost)[A-Z0-9.-]+\.[A-Z]{2,}\b",
    r"\b(?:\+?1[ .-]?)?\(?(?!555)[2-9]\d{2}\)?[ .-]\d{3}[ .-]\d{4}\b",
    r"\b(?!123-45-6789)\d{3}-\d{2}-\d{4}\b",
    r"\b(?!(?:4111111111111111|4242424242424242|5555555555554444)\b)(?:\d[ -]*?){13,19}\b",
))
_SENSITIVE_PARTS = {
    ".env", ".ssh", ".aws", ".config", "keychain", "secrets", "credentials",
    "private", "personal", "userdata", "user-data", "uploads", "attachments",
    "keys", "keystore", "creds",
}
_SENSITIVE_NAME_TOKENS = {
    "credential", "credentials", "secret", "secrets", "private", "key",
    "keys", "keystore", "creds", "password", "passwd", "token", "tokens",
}


def _is_sensitive_path(path):
    normalized = path.replace("\\", "/")
    if normalized.startswith("/") or "\x00" in normalized:
        return True
    components = normalized.casefold().split("/")
    if any(component in {"", ".", ".."} for component in components):
        return True
    for component in components:
        if component in _SENSITIVE_PARTS:
            return True
        stem = component.split(".", 1)[0]
        tokens = {token for token in re.split(r"[-_.]+", stem) if token}
        if tokens & _SENSITIVE_NAME_TOKENS:
            return True
        if re.search(
            r"(?:^|[._-])(?:service[-_]account|account[-_]key|private[-_]key|"
            r"signing[-_]key|access[-_]token|refresh[-_]token|api[-_]key)(?:$|[._-])",
            component,
        ):
            return True
        if component.startswith(("id_rsa", "id_ed25519", "id_ecdsa")):
            return True
    return False


class HydrogenFreeTierError(RuntimeError):
    """Closed-gate failure; never fall back to a different provider or model."""


@dataclass(frozen=True)
class HydrogenEvidenceSnapshot:
    """Immutable local evidence binding used by the SQLite dispatch gate."""
    project_id: str
    project_number: str
    environment: tuple[tuple[str, str], ...]
    expires_at: str
    fingerprint: str


@dataclass(frozen=True)
class ProjectVerification:
    project_id: str
    project_number: str
    model_available: bool
    billing_enabled: bool
    free_tier_operator_confirmed: bool
    quota: dict | None = None
    evidence_snapshot: HydrogenEvidenceSnapshot | None = None


def assert_safe_text(value: str, *, label="input") -> str:
    if not isinstance(value, str) or len(value) > 500_000:
        raise HydrogenFreeTierError(f"The {label} is not valid bounded text.")
    try:
        from workplace_memory import _redact
        if _redact(value) != value:
            raise HydrogenFreeTierError(f"The {label} appears to contain a secret or private key; it was not sent.")
    except HydrogenFreeTierError:
        raise
    except Exception:
        raise HydrogenFreeTierError(f"The {label} could not be safely screened for secrets; it was not sent.") from None
    if any(p.search(value) for p in _SECRET_PATTERNS):
        raise HydrogenFreeTierError(f"The {label} appears to contain a secret or private key; it was not sent.")
    if any(p.search(value) for p in _PERSONAL_PATTERNS):
        raise HydrogenFreeTierError(f"The {label} appears to contain personal information; it was not sent.")
    return value


def assert_safe_snapshot(files):
    if not isinstance(files, dict) or not files or len(files) > 400:
        raise HydrogenFreeTierError("The Free Tier source snapshot is empty or exceeds its file limit.")
    safe, total = {}, 0
    for path, text in files.items():
        if not isinstance(path, str) or not isinstance(text, str):
            raise HydrogenFreeTierError("The Free Tier source snapshot contains invalid data.")
        if _is_sensitive_path(path) or path.casefold().endswith((".pem", ".key", ".p12", ".pfx", ".env")):
            raise HydrogenFreeTierError("The Free Tier source snapshot contains a sensitive path.")
        assert_safe_text(text, label=f"source file {path}")
        size = len(text.encode("utf-8"))
        total += size
        if size > 384_000 or total > 6_000_000:
            raise HydrogenFreeTierError("The Free Tier source snapshot exceeds its byte limit.")
        safe[path] = text
    return safe


def safe_tool_result(value):
    try:
        rendered = json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        raise HydrogenFreeTierError("A tool result could not be safely serialized.") from None
    return assert_safe_text(rendered, label="tool output")


def assert_safe_history(history):
    """Screen task history and retain only structurally usable opaque cursors.

    Provider continuation tokens are local resume handles, not model context.
    A malformed or incomplete cursor is discarded so the verified workspace
    checkpoint can start a fresh interaction; unrelated history remains subject
    to the usual DLP scan and is never silently discarded.
    """
    if not isinstance(history, list) or len(history) > 12:
        raise HydrogenFreeTierError("The Free Tier task history is invalid or exceeds its checkpoint bound.")
    screened, recovered = [], []
    cursor_fields = (
        "provider_interaction_id", "provider_interaction_created_at",
        "provider_continuation_token", "provider_continuation_pending",
    )
    for item in history:
        if not isinstance(item, dict):
            raise HydrogenFreeTierError("The Free Tier task history contains an invalid record.")
        safe_item = dict(item)
        interaction_id = safe_item.pop("provider_interaction_id", None)
        created_at = safe_item.pop("provider_interaction_created_at", None)
        continuation = safe_item.pop("provider_continuation_token", None)
        continuation_pending = safe_item.pop("provider_continuation_pending", False)
        cursor_valid = True
        if interaction_id is not None and (
            not isinstance(interaction_id, str) or not 1 <= len(interaction_id) <= 256
            or any(ord(char) < 32 or ord(char) == 127 for char in interaction_id)
        ):
            cursor_valid = False
        if continuation is not None and (
            not isinstance(continuation, str) or not 1 <= len(continuation) <= 8192
            or any(ord(char) < 32 or ord(char) == 127 for char in continuation)
        ):
            cursor_valid = False
        if created_at is not None:
            if not isinstance(created_at, str) or not created_at:
                cursor_valid = False
            else:
                try:
                    parsed_created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
                    if parsed_created_at.tzinfo is None or parsed_created_at.utcoffset() is None:
                        cursor_valid = False
                except ValueError:
                    cursor_valid = False
        if type(continuation_pending) is not bool:
            cursor_valid = False
        if continuation_pending is True and (
            not isinstance(interaction_id, str) or not isinstance(continuation, str)
            or not isinstance(created_at, str)
        ):
            cursor_valid = False
        if cursor_valid:
            if "provider_interaction_id" in item:
                safe_item["provider_interaction_id"] = interaction_id
            if "provider_interaction_created_at" in item:
                safe_item["provider_interaction_created_at"] = created_at
            if "provider_continuation_token" in item:
                safe_item["provider_continuation_token"] = continuation
            if "provider_continuation_pending" in item:
                safe_item["provider_continuation_pending"] = continuation_pending
        # If cursor metadata is incomplete or malformed, omit all cursor
        # fields as one unit. This deliberately selects checkpoint recovery.
        safe_for_dlp = {key: value for key, value in safe_item.items()
                        if key not in cursor_fields}
        screened.append(safe_for_dlp)
        recovered.append(safe_item)
    safe_tool_result(screened)
    history[:] = recovered
    return history


def _access_token():
    try:
        import google.auth
        from google.auth.transport.requests import Request
        credentials, _ = google.auth.default(scopes=list(CLOUD_SCOPES))
        if not credentials.valid:
            credentials.refresh(Request())
        token = credentials.token
    except Exception:
        raise HydrogenFreeTierError(
            "Read-only Google Cloud credentials are required to verify project and billing status."
        ) from None
    if not isinstance(token, str) or not token:
        raise HydrogenFreeTierError("Google Cloud project verification credentials are unavailable.")
    return token


_ATTESTATION_EVIDENCE = (
    ("FRISBEE_HYDROGEN_OPERATOR_ATTESTATION", "operator_age_professional_use",
     {"operator_at_least_18": True, "professional_business_use": True}, timedelta(hours=24)),
    ("FRISBEE_HYDROGEN_API_CLIENT_AUDIENCE_ATTESTATION", "api_client_audience",
     {"not_directed_to_or_likely_accessed_by_under_18": True}, timedelta(hours=24)),
    ("GEMINI_HYDROGEN_FREE_TIER_ATTESTATION", "ai_studio_free_tier",
     {"free_tier_confirmed": True}, timedelta(hours=24)),
    ("GEMINI_HYDROGEN_PREPAY_ATTESTATION", "ai_studio_prepay",
     {"no_prepay_confirmed": True}, timedelta(hours=24)),
)
_QUOTA_EVIDENCE = (
    ("rpm", "GEMINI_HYDROGEN_RPM_EVIDENCE"),
    ("input_tpm", "GEMINI_HYDROGEN_INPUT_TPM_EVIDENCE"),
    ("rpd", "GEMINI_HYDROGEN_RPD_EVIDENCE"),
)
_EVIDENCE_ENV_NAMES = (
    "GEMINI_HYDROGEN_PROJECT_ID",
    *(name for name, *_ in _ATTESTATION_EVIDENCE),
    *(name for _, name in _QUOTA_EVIDENCE),
)


def _capture_hydrogen_evidence_environment():
    """Capture the exact configured evidence bytes without performing I/O."""
    return tuple((name, os.getenv(name, "")) for name in _EVIDENCE_ENV_NAMES)


def _assert_hydrogen_evidence_environment_unchanged(snapshot):
    if _capture_hydrogen_evidence_environment() != snapshot:
        raise HydrogenFreeTierError(
            "Hydrogen project or operator/quota evidence changed during verification; refresh and retry."
        )


def _evidence_fingerprint(project_id, project_number, environment):
    encoded = json.dumps({
        "project_id": project_id,
        "project_number": project_number,
        "environment": list(environment),
    }, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _parse_evidence_time(evidence, env_name):
    try:
        observed_raw, expiry_raw = evidence.get("observed_at"), evidence.get("expires_at")
        if not isinstance(observed_raw, str) or not isinstance(expiry_raw, str):
            raise ValueError
        observed = datetime.fromisoformat(observed_raw.replace("Z", "+00:00"))
        expiry = datetime.fromisoformat(expiry_raw.replace("Z", "+00:00"))
        if (observed.tzinfo is None or observed.utcoffset() is None
                or expiry.tzinfo is None or expiry.utcoffset() is None):
            raise ValueError
        return observed.astimezone(timezone.utc), expiry.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        raise HydrogenFreeTierError(
            f"{env_name} requires timezone-aware observed_at and expires_at timestamps."
        ) from None


def _validate_hydrogen_evidence(project_id, environment, current):
    """Pure local validation of all evidence records against one current clock."""
    if (not isinstance(environment, tuple) or len(environment) != len(_EVIDENCE_ENV_NAMES)
            or any(not isinstance(name, str) or not isinstance(raw, str) or len(raw) > 8192
                   for name, raw in environment)
            or sum(len(raw) for _, raw in environment) > 32768):
        raise HydrogenFreeTierError("The Hydrogen evidence snapshot exceeds its bounded size.")
    values = dict(environment)
    if values.get("GEMINI_HYDROGEN_PROJECT_ID", "").strip() != project_id:
        raise HydrogenFreeTierError("The configured Gemini project changed during evidence validation.")
    earliest_expiry = None
    for env_name, category, required_claims, maximum_age in _ATTESTATION_EVIDENCE:
        guidance = {
            "operator_age_professional_use": "Confirm an adult operator and eligible professional/business developer use.",
            "api_client_audience": "Confirm the API Client is not directed to or likely accessed by under-18 users.",
            "ai_studio_free_tier": "Inspect this exact project in AI Studio and record its Free Tier status.",
            "ai_studio_prepay": "Inspect this exact project in AI Studio and record its Prepay status.",
        }[category]
        try:
            evidence = json.loads(values.get(env_name, ""))
        except (TypeError, ValueError):
            raise HydrogenFreeTierError(
                f"{env_name} is missing or malformed. {guidance} Add a fresh project-bound JSON attestation."
            ) from None
        if (not isinstance(evidence, dict)
                or type(evidence.get("schema_version")) is not int or evidence["schema_version"] != 1
                or evidence.get("project_id") != project_id or evidence.get("category") != category
                or evidence.get("operator_confirmation") is not True
                or not isinstance(evidence.get("operator_id"), str)
                or not evidence["operator_id"].strip() or len(evidence["operator_id"]) > 128
                or not isinstance(evidence.get("evidence_ref"), str)
                or not evidence["evidence_ref"].strip() or len(evidence["evidence_ref"]) > 500
                or not isinstance(evidence.get("claims"), dict)
                or any(evidence["claims"].get(key) is not expected
                       for key, expected in required_claims.items())
                or any(pattern.search(evidence.get("evidence_ref", "")) for pattern in _SECRET_PATTERNS)
                or any(pattern.search(evidence.get("operator_id", "")) for pattern in _SECRET_PATTERNS)):
            raise HydrogenFreeTierError(
                f"{env_name} is not a matching explicit project-bound operator attestation. {guidance}"
            )
        observed, expiry = _parse_evidence_time(evidence, env_name)
        if (observed > current or expiry <= current or expiry <= observed
                or current - observed > maximum_age or expiry - observed > maximum_age):
            raise HydrogenFreeTierError(
                f"{env_name} is future-dated, expired, or older than 24 hours. {guidance}"
            )
        earliest_expiry = expiry if earliest_expiry is None else min(earliest_expiry, expiry)

    metrics, present = {}, 0
    for metric, env_name in _QUOTA_EVIDENCE:
        raw = values.get(env_name, "")
        if not raw.strip():
            metrics[metric] = {"status": "unknown", "value": None}
            continue
        try:
            evidence = json.loads(raw)
        except (TypeError, ValueError):
            raise HydrogenFreeTierError(
                f"{env_name} is malformed; record this metric independently from the AI Studio quota dashboard."
            ) from None
        if (not isinstance(evidence, dict)
                or type(evidence.get("schema_version")) is not int or evidence["schema_version"] != 1
                or evidence.get("project_id") != project_id or evidence.get("metric") != metric
                or evidence.get("source") != "ai_studio_dashboard"
                or type(evidence.get("value")) is not int or evidence["value"] <= 0
                or evidence.get("operator_confirmation") is not True
                or not isinstance(evidence.get("operator_id"), str)
                or not evidence["operator_id"].strip() or len(evidence["operator_id"]) > 128
                or not isinstance(evidence.get("evidence_ref"), str)
                or not evidence["evidence_ref"].strip() or len(evidence["evidence_ref"]) > 500
                or any(pattern.search(evidence.get("evidence_ref", "")) for pattern in _SECRET_PATTERNS)
                or any(pattern.search(evidence.get("operator_id", "")) for pattern in _SECRET_PATTERNS)):
            raise HydrogenFreeTierError(
                f"{env_name} is not valid independent project-bound evidence for {metric}."
            )
        observed, expiry = _parse_evidence_time(evidence, env_name)
        maximum_age = timedelta(hours=1)
        if (observed > current or expiry <= current or expiry <= observed
                or current - observed > maximum_age or expiry - observed > maximum_age):
            raise HydrogenFreeTierError(
                f"{env_name} is future-dated, expired, or older than one hour; refresh only this metric."
            )
        earliest_expiry = expiry if earliest_expiry is None else min(earliest_expiry, expiry)
        present += 1
        metrics[metric] = {
            "status": "operator_attested", "value": evidence["value"],
            "observed_at": observed.isoformat(), "expires_at": expiry.isoformat(),
        }

    quota = {
        "rpm": metrics["rpm"]["value"], "input_tpm": metrics["input_tpm"]["value"],
        "rpd": metrics["rpd"]["value"], "metrics": metrics,
        "source": "unknown" if present == 0 else (
            "operator_attested_all_metrics" if present == 3 else "operator_attested_partial"
        ),
        "provenance": "operator_attested_not_provider_verified",
    }
    return quota, earliest_expiry


def _verification_time(now=None, clock=None):
    if now is not None and clock is not None:
        raise HydrogenFreeTierError("Supply either a fixed verification time or a clock, not both.")
    current = now if now is not None else (clock() if callable(clock) else datetime.now(timezone.utc))
    if not isinstance(current, datetime) or current.tzinfo is None or current.utcoffset() is None:
        raise HydrogenFreeTierError("Hydrogen evidence validation requires a timezone-aware clock.")
    return current.astimezone(timezone.utc)


def validate_dispatch_evidence_snapshot(snapshot, project_id, current):
    """Revalidate a frozen evidence snapshot locally at the actual dispatch boundary.

    This function must remain deterministic and free of network, filesystem, or
    credential-provider calls: storage invokes it only after BEGIN IMMEDIATE.
    """
    if (not isinstance(snapshot, HydrogenEvidenceSnapshot)
            or not isinstance(project_id, str) or snapshot.project_id != project_id
            or not isinstance(snapshot.project_number, str)
            or not re.fullmatch(r"[0-9]{1,32}", snapshot.project_number)
            or not isinstance(snapshot.environment, tuple)
            or not isinstance(snapshot.fingerprint, str)
            or not re.fullmatch(r"[a-f0-9]{64}", snapshot.fingerprint)):
        raise HydrogenFreeTierError("The Hydrogen dispatch evidence snapshot is invalid.")
    if _capture_hydrogen_evidence_environment() != snapshot.environment:
        raise HydrogenFreeTierError(
            "Hydrogen project or operator/quota evidence changed before dispatch."
        )
    expected = _evidence_fingerprint(
        snapshot.project_id, snapshot.project_number, snapshot.environment,
    )
    if expected != snapshot.fingerprint:
        raise HydrogenFreeTierError("The Hydrogen dispatch evidence fingerprint does not match.")
    quota, earliest_expiry = _validate_hydrogen_evidence(
        project_id, snapshot.environment, _verification_time(now=current),
    )
    if earliest_expiry is None or earliest_expiry.isoformat() != snapshot.expires_at:
        raise HydrogenFreeTierError("The Hydrogen dispatch evidence expiry snapshot does not match.")
    return quota


def verify_project(api_key, *, access_token=None, http_get=None, now=None,
                   clock=None, quota_only=False):
    """Verify the Google project, then validate an immutable evidence snapshot at completion."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise HydrogenFreeTierError("A Gemini API key is required.")
    evidence_environment = _capture_hydrogen_evidence_environment()
    evidence_values = dict(evidence_environment)
    project_id = evidence_values.get("GEMINI_HYDROGEN_PROJECT_ID", "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project_id):
        raise HydrogenFreeTierError("Set GEMINI_HYDROGEN_PROJECT_ID to the dedicated Gemini project ID.")

    # Structural and initial-time validation rejects malformed input early.
    # This clock reading is never reused as dispatch evidence: the exact same
    # records are checked again against a new clock after all Google requests.
    _validate_hydrogen_evidence(
        project_id, evidence_environment, _verification_time(now=now, clock=clock),
    )

    project_number = ""
    if not quota_only:
        headers = {"Authorization": "Bearer " + (access_token or _access_token())}
        raw_get = http_get or httpx.get

        def get(*args, **kwargs):
            response = raw_get(*args, **kwargs)
            _assert_hydrogen_evidence_environment_unchanged(evidence_environment)
            return response

        try:
            key_response = get(
                API_KEYS_LOOKUP, params={"keyString": api_key}, headers=headers,
                timeout=15, follow_redirects=False,
            )
            key_response.raise_for_status()
            key_data = key_response.json()
            if not isinstance(key_data, dict):
                raise HydrogenFreeTierError("Google did not return a valid Gemini API-key ownership response.")
            parent = key_data.get("parent")
            match = re.fullmatch(r"projects/([0-9]+)/locations/global", parent) if isinstance(parent, str) else None
            key_name = key_data.get("name")
            if (not match or not isinstance(key_name, str)
                    or not re.fullmatch(r"projects/" + match.group(1) + r"/locations/global/keys/[^/]+", key_name)):
                raise HydrogenFreeTierError("Google did not verify the Gemini key's owning project.")
            project_number = match.group(1)

            project_response = get(
                RESOURCE_MANAGER + project_number, headers=headers,
                timeout=15, follow_redirects=False,
            )
            project_response.raise_for_status()
            project = project_response.json()
            if (not isinstance(project, dict)
                    or not isinstance(project.get("name"), str)
                    or project.get("name") != f"projects/{project_number}"
                    or not isinstance(project.get("projectId"), str)
                    or project.get("projectId") != project_id
                    or not isinstance(project.get("state"), str)
                    or project.get("state") != "ACTIVE"):
                raise HydrogenFreeTierError(
                    "The Gemini key owner does not match the exact configured active Resource Manager v3 project."
                )

            billing_response = get(
                CLOUD_BILLING + project_id + "/billingInfo", headers=headers,
                timeout=15, follow_redirects=False,
            )
            billing_response.raise_for_status()
            billing = billing_response.json()
            if (not isinstance(billing, dict) or billing.get("projectId") != project_id
                    or billing.get("billingEnabled") is not False
                    or billing.get("billingAccountName") not in ("", None)):
                raise HydrogenFreeTierError("Cloud Billing is enabled or its status could not be verified.")

            page_token, available = None, False
            for _ in range(20):
                params = {"pageSize": 100}
                if page_token:
                    params["pageToken"] = page_token
                response = get(
                    GEMINI_MODELS, params=params, headers={"x-goog-api-key": api_key},
                    timeout=15, follow_redirects=False,
                )
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, dict) or not isinstance(payload.get("models", []), list):
                    raise HydrogenFreeTierError("Google returned a malformed Gemini model-availability response.")
                models = payload.get("models", [])
                available = available or any(
                    (model.get("baseModelId") or str(model.get("name", "")).removeprefix("models/")) == MODEL_ID
                    and "generateContent" in (model.get("supportedGenerationMethods") or [])
                    for model in models if isinstance(model, dict)
                )
                page_token = payload.get("nextPageToken")
                if page_token is not None and (not isinstance(page_token, str) or not page_token):
                    raise HydrogenFreeTierError("Google returned a malformed Gemini model-list page token.")
                if available or not page_token:
                    break
            if not available:
                raise HydrogenFreeTierError("Gemini 4 Hydrogen is not listed as available to the verified project.")
        except HydrogenFreeTierError as exc:
            if api_key in str(exc):
                raise HydrogenFreeTierError("Google Free Tier project verification failed.") from None
            raise
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            detail = f" (HTTP {status})" if isinstance(status, int) else ""
            # Never include the transport exception, request URL, headers or raw API key.
            raise HydrogenFreeTierError("Google Free Tier project verification failed" + detail + ".") from None

    # Timestamp evidence only after all external Google operations (including
    # credential refresh and every model-list page) have completed.
    _assert_hydrogen_evidence_environment_unchanged(evidence_environment)
    current = _verification_time(now=now, clock=clock)
    quota, expires_at = _validate_hydrogen_evidence(
        project_id, evidence_environment, current,
    )
    if expires_at is None:
        raise HydrogenFreeTierError("The Hydrogen evidence snapshot has no bounded expiry.")
    if quota_only:
        # Quota display/refresh callers do not prove Google project identity;
        # their result is deliberately not a dispatch-capable snapshot.
        return ProjectVerification(project_id, "", True, False, True, quota)
    snapshot = HydrogenEvidenceSnapshot(
        project_id=project_id,
        project_number=project_number,
        environment=evidence_environment,
        expires_at=expires_at.isoformat(),
        fingerprint=_evidence_fingerprint(project_id, project_number, evidence_environment),
    )
    return ProjectVerification(project_id, project_number, True, False, True, quota, snapshot)



def _get(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _plain(value):
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="python", exclude_none=True)
        except TypeError:
            return value.model_dump(exclude_none=True)
    return value if isinstance(value, dict) else value


_INTERACTION_STATUSES = frozenset({
    "in_progress", "requires_action", "completed", "failed", "cancelled",
    "incomplete", "budget_exceeded", "queued", "idle", "requires_continuation",
})
_MAX_INTERACTION_ID_LENGTH = 256
_MAX_CONTINUATION_TOKEN_LENGTH = 8192
# Google AI Studio's Gemini API Free Tier retains stored Interactions for one day.
# Stop reusing resumable cursors after 20 hours to preserve a four-hour safety margin.
INTERACTION_CURSOR_MAX_AGE = timedelta(hours=20)


def _utc_now():
    return datetime.now(timezone.utc)


def _parse_interaction_created_at(value):
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            return None
        return parsed.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def interaction_cursor_is_fresh(created_at, *, now=None):
    """Require a timezone-aware stored-Interaction timestamp inside the safety window."""
    created = _parse_interaction_created_at(created_at)
    current = now if now is not None else _utc_now()
    if isinstance(current, str):
        current = _parse_interaction_created_at(current)
    elif isinstance(current, datetime):
        if current.tzinfo is None or current.utcoffset() is None:
            return False
        current = current.astimezone(timezone.utc)
    else:
        return False
    if created is None or current is None:
        return False
    age = current - created
    return timedelta(0) <= age < INTERACTION_CURSOR_MAX_AGE


def _cursor_created_at(interaction_id, provider_created_at, request_started_at,
                       previous_interaction_id=None, previous_created_at=None):
    """Return a conservative creation timestamp for a resumable stored Interaction.

    When Google supplies created, use that timestamp. If a stream only identifies
    the Interaction ID, request start is a safe lower bound. For the same ID,
    preserve the earliest trustworthy timestamp rather than refreshing its age.
    """
    if not _valid_cursor_component(interaction_id, maximum=_MAX_INTERACTION_ID_LENGTH):
        return None
    provider_created = _parse_interaction_created_at(provider_created_at)
    request_started = _parse_interaction_created_at(request_started_at)
    candidates = []
    if provider_created is not None:
        candidates.append(provider_created)
    elif request_started is not None:
        candidates.append(request_started)
    if interaction_id == previous_interaction_id:
        previous_created = _parse_interaction_created_at(previous_created_at)
        if previous_created is not None:
            candidates.append(previous_created)
    if not candidates:
        return None
    return min(candidates).isoformat()


def _valid_cursor_component(value, *, maximum):
    return (
        isinstance(value, str)
        and 0 < len(value) <= maximum
        and not any(ord(char) < 0x20 or 0x7f <= ord(char) <= 0x9f for char in value)
    )


def _validated_continuation_cursor(interaction_id, token):
    """Validate the paired provider cursor without interpreting its contents."""
    if not _valid_cursor_component(
            interaction_id, maximum=_MAX_INTERACTION_ID_LENGTH):
        return None
    if not _valid_cursor_component(
            token, maximum=_MAX_CONTINUATION_TOKEN_LENGTH):
        return None
    return interaction_id, token


class CompatMessage:
    def __init__(self, content, calls):
        self.content, self.tool_calls = content or None, calls

    def model_dump(self, exclude_none=True):
        return {
            "role": "assistant", "content": self.content,
            "tool_calls": [{
                "id": c.id, "type": "function",
                "function": {"name": c.function.name, "arguments": c.function.arguments},
            } for c in self.tool_calls],
        }


class GeminiHydrogenFreeAdapter:
    """Host-controlled Interactions API with declared client-side function tools only."""
    def __init__(self, api_key, *, previous_interaction_id=None, continuation_token=None,
                 previous_interaction_created_at=None, client=None, verifier=verify_project,
                 initial_verification=None, pace=None, public_source_verifier=None):
        self.api_key = api_key
        self._client, self._verifier = client, verifier
        self._pace = pace or time.sleep
        self._public_source_verifier = public_source_verifier
        if initial_verification is None:
            initial_verification = self._verifier(api_key)
        initial_project_id = _get(initial_verification, "project_id")
        if not isinstance(initial_project_id, str) or not initial_project_id:
            raise HydrogenFreeTierError("The Gemini Free Tier adapter requires a verified owning project.")
        self._verified_project_id = initial_project_id
        self._verified_project_number = _get(initial_verification, "project_number")
        cursor_supplied = previous_interaction_id is not None or continuation_token is not None
        if cursor_supplied and (
            not _valid_cursor_component(previous_interaction_id, maximum=_MAX_INTERACTION_ID_LENGTH)
            or (continuation_token is not None and not _valid_cursor_component(
                continuation_token, maximum=_MAX_CONTINUATION_TOKEN_LENGTH))
            or not interaction_cursor_is_fresh(previous_interaction_created_at)
        ):
            raise HydrogenFreeTierError(
                "The stored Gemini Interaction cursor is missing a trustworthy creation time or has expired; "
                "resume from the verified local checkpoint instead."
            )
        self.interaction_id = previous_interaction_id
        self.continuation_token = continuation_token
        self.interaction_created_at = (
            _parse_interaction_created_at(previous_interaction_created_at).isoformat()
            if cursor_supplied else None
        )
        self._sent_count = 0
        self._resume_pending = previous_interaction_id is not None and continuation_token is None
        self._system_instruction = None
        self._call_names = {}
        self._continuation_pending = continuation_token is not None

    def _sdk(self):
        if self._client is None:
            from google import genai
            from google.genai import types
            self._client = genai.Client(
                api_key=self.api_key,
                http_options=types.HttpOptions(
                    timeout=45_000,
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._client

    @staticmethod
    def _tools(tools):
        result = []
        for item in tools or []:
            fn = item.get("function") if isinstance(item, dict) else None
            if not isinstance(fn, dict) or not isinstance(fn.get("name"), str):
                raise HydrogenFreeTierError("Invalid host function declaration.")
            result.append({
                "type": "function", "name": fn["name"],
                "description": str(fn.get("description") or "")[:1000],
                "parameters": fn.get("parameters") or {"type": "object", "properties": {}},
            })
        return result

    @staticmethod
    def _estimate_input_tokens(messages, declarations, request_kwargs):
        """Conservative local preflight estimate; never represented as Google-reported usage."""
        try:
            serialized = json.dumps(
                {"messages": messages, "tools": declarations, "request": request_kwargs},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeError):
            raise HydrogenFreeTierError(
                "The Hydrogen request could not be safely estimated for input-TPM reservation."
            ) from None
        # Count each UTF-8 byte as at least one local token and add protocol
        # headroom per message, tool and request field. This intentionally
        # errs high; it is not a provider token count or billing record.
        return len(serialized) + 128 * (len(messages) + len(declarations) + len(request_kwargs) + 1) + 64

    def _verify_public_source(self):
        if not callable(self._public_source_verifier):
            raise HydrogenFreeTierError(
                "The current public GitHub source cannot be reverified; Hydrogen inference is blocked."
            )
        try:
            verified = self._public_source_verifier()
        except Exception:
            raise HydrogenFreeTierError(
                "The current authenticated GitHub public-source verification failed; inference is blocked."
            ) from None
        if verified is not True:
            raise HydrogenFreeTierError(
                "The current authenticated GitHub public-source verification failed; inference is blocked."
            )

    def create(self, model, messages, tools, *, tool_choice="auto", max_tokens=4096, temperature=0):
        """Create one streamed Interactions turn using host-declared client-side tools."""
        if model != MODEL_ID:
            raise HydrogenFreeTierError("The Hydrogen Free Tier adapter only accepts the canonical model ID.")
        if tool_choice != "auto" or temperature != 0:
            raise HydrogenFreeTierError("Unsupported model options for the Hydrogen Free Tier route.")
        if type(max_tokens) is not int or not 1 <= max_tokens <= 4096:
            raise HydrogenFreeTierError("Hydrogen Free Tier output budget is invalid.")
        verification = self._verifier(self.api_key)
        safe = []
        for item in messages:
            if item.get("role") in {"system", "user"} and isinstance(item.get("content"), str):
                assert_safe_text(item["content"], label="model context")
                safe.append(item)
        declarations = self._tools(tools)
        allowed = {x["name"] for x in declarations}
        kwargs = {"model": MODEL_ID, "tools": declarations, "store": True,
                  "stream": True, "automatic_continuation": False,
                  "generation_config": {"max_output_tokens": max_tokens,
                                        "temperature": temperature}}
        new_messages = []

        if self.interaction_id is None:
            system = "\n\n".join(x["content"] for x in safe if x["role"] == "system")
            prompt = "\n\n".join(x["content"] for x in safe if x["role"] == "user")
            kwargs["input"] = assert_safe_text(prompt, label="initial prompt")
            if system:
                self._system_instruction = assert_safe_text(system, label="system instruction")
            if self._system_instruction:
                kwargs["system_instruction"] = self._system_instruction
        elif self._resume_pending:
            system = "\n\n".join(x["content"] for x in safe if x["role"] == "system")
            if system:
                self._system_instruction = assert_safe_text(system, label="system instruction")
            kwargs["previous_interaction_id"] = self.interaction_id
            kwargs["input"] = assert_safe_text(
                "Resume from the host-verified checkpoint in the restored isolated workspace. "
                "Inspect current workspace state first; do not repeat completed tool operations.",
                label="checkpoint continuation",
            )
            if self._system_instruction:
                kwargs["system_instruction"] = self._system_instruction
            self._sent_count = len(messages)
            self._resume_pending = False
        elif self._continuation_pending:
            kwargs["previous_interaction_id"] = self.interaction_id
            kwargs["continuation_token"] = self.continuation_token
        else:
            if self._system_instruction:
                kwargs["system_instruction"] = self._system_instruction
            assistant_indices = [
                index for index, item in enumerate(messages)
                if isinstance(item, dict) and item.get("role") == "assistant"
            ]
            if not assistant_indices:
                raise HydrogenFreeTierError("No completed assistant turn is available for Interactions continuation.")
            assistant_index = assistant_indices[-1]
            latest_assistant = messages[assistant_index]
            calls = latest_assistant.get("tool_calls") or []
            inputs = []
            if calls:
                expected = {}
                for call in calls:
                    function = call.get("function") if isinstance(call, dict) else None
                    call_id = call.get("id") if isinstance(call, dict) else None
                    name = function.get("name") if isinstance(function, dict) else None
                    if (not isinstance(call_id, str) or not isinstance(name, str)
                            or self._call_names.get(call_id) != name):
                        raise HydrogenFreeTierError("The latest model function-call group is not authorized.")
                    expected[call_id] = name
                results = {}
                for item in messages[assistant_index + 1:]:
                    if isinstance(item, dict) and item.get("role") == "tool":
                        call_id = item.get("tool_call_id")
                        if call_id in expected:
                            if call_id in results:
                                raise HydrogenFreeTierError("A host function result was duplicated.")
                            text = assert_safe_text(str(item.get("content", "")), label="tool result")
                            try:
                                results[call_id] = json.loads(text)
                            except (TypeError, ValueError):
                                raise HydrogenFreeTierError("A host function result is not valid JSON.") from None
                if set(results) != set(expected):
                    raise HydrogenFreeTierError("The latest function-call group is incomplete; it cannot be continued.")
                for call_id, name in expected.items():
                    inputs.append({
                        "type": "function_result",
                        "name": name,
                        "call_id": call_id,
                        "result": [{
                            "type": "text",
                            "text": json.dumps(results[call_id], ensure_ascii=False),
                        }],
                    })
            for item in messages[assistant_index + 1:]:
                if isinstance(item, dict) and item.get("role") == "user":
                    inputs.append({"type": "text", "text": assert_safe_text(
                        str(item.get("content", "")), label="follow-up context")})
            if not inputs:
                raise HydrogenFreeTierError("No validated function result or follow-up was supplied.")
            kwargs["previous_interaction_id"] = self.interaction_id
            kwargs["input"] = inputs

        project_id = _get(verification, "project_id")
        if (not isinstance(project_id, str) or not project_id
                or project_id != self._verified_project_id):
            raise HydrogenFreeTierError("The verified Free Tier project identity changed before dispatch.")

        def limit(name, evidence):
            number = evidence.get(name) if isinstance(evidence, dict) else None
            if number is None:
                return None
            if type(number) is not int or number <= 0:
                raise HydrogenFreeTierError(
                    "A configured Free Tier quota observation is malformed; inference is blocked."
                )
            return number

        try:
            from storage import (
                reserve_hydrogen_free_request, dispatch_hydrogen_free_request,
                settle_hydrogen_free_request, release_hydrogen_free_request,
            )
        except Exception:
            raise HydrogenFreeTierError("The Free Tier quota ledger is unavailable; inference is blocked.") from None

        current_quota = _get(verification, "quota")
        if not isinstance(current_quota, dict):
            current_quota = {"rpm": None, "input_tpm": None, "rpd": None}
        rpm_limit = limit("rpm", current_quota)
        input_tpm_limit = limit("input_tpm", current_quota)
        rpd_limit = limit("rpd", current_quota)
        hop_interval = max(1.0, 60.0 / rpm_limit) if rpm_limit is not None else 60.0
        streamed_text = []
        input_total = output_total = 0
        usage_known = True
        usage_seen = False
        interaction = None
        first_hop = True

        # The GenAI SDK's automatic continuation can issue multiple HTTP
        # requests inside one stream. Disable it and reserve/settle quota for
        # each continuation hop explicitly.
        while interaction is None:
            if (self.interaction_id is not None
                    and (self._resume_pending or self._continuation_pending)
                    and not interaction_cursor_is_fresh(self.interaction_created_at)):
                raise HydrogenFreeTierError(
                    "The stored Gemini Interaction cursor reached the local retention safety limit; "
                    "restart from the verified checkpoint."
                )
            # Capture before dispatch; this is a conservative lower bound if
            # a stream disconnects before Google returns the provider timestamp.
            hop_request_started_at = _utc_now().isoformat()
            stream_interaction_id = self.interaction_id
            stream_interaction_created_at = self.interaction_created_at
            quota_event = None
            dispatch_started = False
            hop_input = hop_output = 0
            hop_usage_known = True
            hop_usage_seen = False
            continuation = None
            try:
                if not first_hop:
                    # Continuation HTTP hops count as separate requests. Pace
                    # each hop even when the dashboard RPM value is unknown.
                    self._pace(hop_interval)
                # The create-entry verification is the pre-reservation view for
                # hop one; each later continuation hop obtains a new view here.
                latest_verification = (
                    verification if first_hop else self._verifier(self.api_key)
                )
                latest_project_id = _get(latest_verification, "project_id")
                latest_project_number = _get(latest_verification, "project_number")
                if (latest_project_id != self._verified_project_id
                        or (self._verified_project_number and
                            latest_project_number != self._verified_project_number)):
                    raise HydrogenFreeTierError(
                        "The verified Free Tier project identity changed before inference dispatch."
                    )
                evidence_snapshot = _get(latest_verification, "evidence_snapshot")
                if (not isinstance(evidence_snapshot, HydrogenEvidenceSnapshot)
                        or evidence_snapshot.project_id != latest_project_id
                        or evidence_snapshot.project_number != latest_project_number):
                    raise HydrogenFreeTierError(
                        "The current Google verification did not provide an immutable dispatch evidence snapshot."
                    )
                current_quota = _get(latest_verification, "quota")
                if not isinstance(current_quota, dict):
                    current_quota = {"rpm": None, "input_tpm": None, "rpd": None}
                rpm_limit = limit("rpm", current_quota)
                input_tpm_limit = limit("input_tpm", current_quota)
                rpd_limit = limit("rpd", current_quota)
                first_hop = False
                hop_kwargs = dict(kwargs)
                hop_kwargs["automatic_continuation"] = False
                estimated_input_tokens = self._estimate_input_tokens(
                    messages, declarations, hop_kwargs,
                )
                # Finish local SDK setup and authenticated source revalidation before
                # taking the final quota reservation. No slow preflight work may
                # age the rolling-window timestamp.
                sdk = self._sdk()
                self._verify_public_source()
                try:
                    quota_event = reserve_hydrogen_free_request(
                        project_id, model_id=MODEL_ID,
                        estimated_input_tokens=estimated_input_tokens,
                        rpm_limit=rpm_limit, input_tpm_limit=input_tpm_limit,
                        rpd_limit=rpd_limit,
                        evidence_snapshot=evidence_snapshot,
                    )
                    # The ledger checks this immutable snapshot after BEGIN
                    # IMMEDIATE, with local parsing only and no Google network calls.
                    hop_interval = max(1.0, 60.0 / rpm_limit) if rpm_limit is not None else 60.0
                    dispatch_hydrogen_free_request(
                        quota_event, rpm_limit=rpm_limit,
                        input_tpm_limit=input_tpm_limit, rpd_limit=rpd_limit,
                        evidence_snapshot=evidence_snapshot,
                    )
                    dispatch_started = True
                except HydrogenFreeTierError:
                    # Preserve sanitized evidence-gate diagnostics. The outer
                    # handler releases this reservation before any HTTP dispatch.
                    raise
                except Exception:
                    error = HydrogenFreeTierError(
                        "The configured Free Tier quota is exhausted or cannot be verified."
                    )
                    error.status_code = 429
                    raise error from None

                stream = sdk.interactions.create(**hop_kwargs)
                if hasattr(stream, "steps"):
                    candidate = stream
                    usage = _get(candidate, "usage")
                    input_value = _get(usage, "total_input_tokens") if usage is not None else None
                    output_value = _get(usage, "total_output_tokens") if usage is not None else None
                    if (type(input_value) is int and input_value >= 0
                            and type(output_value) is int and output_value >= 0):
                        hop_input, hop_output, hop_usage_seen = input_value, output_value, True
                    else:
                        hop_usage_known = False
                    status = _get(candidate, "status")
                    if status == "requires_continuation":
                        candidate_id = _get(candidate, "id")
                        candidate_token = _get(candidate, "continuation_token")
                        cursor_pair = _validated_continuation_cursor(candidate_id, candidate_token)
                        created_at = _cursor_created_at(
                            candidate_id, _get(candidate, "created"),
                            hop_request_started_at, stream_interaction_id,
                            stream_interaction_created_at,
                        )
                        if cursor_pair is not None and created_at is not None:
                            continuation = (*cursor_pair, created_at)
                            self.interaction_id, self.continuation_token = cursor_pair
                            self.interaction_created_at = created_at
                            self._continuation_pending = True
                        partial = _get(candidate, "output_text")
                        if isinstance(partial, str) and partial:
                            streamed_text.append(partial)
                    elif status in {"completed", "requires_action"}:
                        interaction = candidate
                    else:
                        error = HydrogenFreeTierError(
                            "Gemini returned an incomplete Interactions response; the task remains checkpointed."
                        )
                        error.status_code = 503
                        raise error
                else:
                    for event in stream:
                        event_type = _get(event, "event_type")
                        if event_type == "interaction.created":
                            created_event = _get(event, "interaction")
                            created_id = _get(created_event, "id")
                            if _valid_cursor_component(
                                    created_id, maximum=_MAX_INTERACTION_ID_LENGTH):
                                stream_interaction_created_at = _cursor_created_at(
                                    created_id, _get(created_event, "created"),
                                    hop_request_started_at, stream_interaction_id,
                                    stream_interaction_created_at,
                                )
                                stream_interaction_id = created_id
                        elif event_type == "interaction.status_update":
                            status_update = event
                            update_status = _get(status_update, "status")
                            update_id = _get(status_update, "interaction_id")
                            update_token = _get(status_update, "continuation_token")
                            if (not isinstance(update_status, str)
                                    or update_status not in _INTERACTION_STATUSES):
                                # Ignore malformed metadata; never overwrite a
                                # previously verified resumable cursor.
                                continue
                            # event_id is deliberately not consumed: it resumes
                            # the SSE event log, not the model decode. This host
                            # integration resumes only from continuation_token.
                            if update_token is not None:
                                cursor_pair = _validated_continuation_cursor(
                                    update_id, update_token,
                                )
                                if (cursor_pair is not None
                                        and update_id == stream_interaction_id
                                        and isinstance(stream_interaction_created_at, str)
                                        and _parse_interaction_created_at(stream_interaction_created_at)
                                        and update_status in {"in_progress", "requires_continuation"}):
                                    cursor, token = cursor_pair
                                    # Status updates have no created timestamp.
                                    # Preserve the time captured for interaction.created.
                                    continuation = (cursor, token, stream_interaction_created_at)
                                    self.interaction_id = cursor
                                    self.continuation_token = token
                                    self.interaction_created_at = stream_interaction_created_at
                                    self._continuation_pending = True
                            usage = _get(status_update, "usage")
                            if usage is not None:
                                input_value = _get(usage, "total_input_tokens")
                                output_value = _get(usage, "total_output_tokens")
                                if (type(input_value) is int and input_value >= 0
                                        and type(output_value) is int and output_value >= 0):
                                    hop_input, hop_output = input_value, output_value
                                    hop_usage_seen = True
                                    hop_usage_known = True
                                else:
                                    hop_usage_known = False
                                    hop_usage_seen = False
                        elif event_type == "step.delta":
                            delta = _get(event, "delta")
                            if _get(delta, "type") == "text":
                                value = _get(delta, "text")
                                if isinstance(value, str):
                                    streamed_text.append(value)
                        elif event_type == "error":
                            raw_error = _get(event, "error")
                            status = _get(raw_error, "code") or _get(raw_error, "status_code")
                            try:
                                status = int(status)
                            except (TypeError, ValueError):
                                status = None
                            error = HydrogenFreeTierError(
                                "Google returned an Interactions stream error; no automatic retry or paid fallback was attempted."
                            )
                            error.status_code = status
                            raise error
                        elif event_type == "interaction.completed":
                            candidate = _get(event, "interaction")
                            if candidate is None:
                                continue
                            usage = _get(candidate, "usage")
                            input_value = _get(usage, "total_input_tokens") if usage is not None else None
                            output_value = _get(usage, "total_output_tokens") if usage is not None else None
                            if (type(input_value) is int and input_value >= 0
                                    and type(output_value) is int and output_value >= 0):
                                # Usage metadata is a hop-level snapshot, not a delta.
                                hop_input, hop_output = input_value, output_value
                                hop_usage_seen = True
                                hop_usage_known = True
                            else:
                                hop_usage_known = False
                            status = _get(candidate, "status")
                            if status == "requires_continuation":
                                cursor_pair = _validated_continuation_cursor(
                                    _get(candidate, "id"),
                                    _get(candidate, "continuation_token"),
                                )
                                if cursor_pair is not None:
                                    cursor, token = cursor_pair
                                    created_at = _cursor_created_at(
                                        cursor, _get(candidate, "created"),
                                        hop_request_started_at, stream_interaction_id,
                                        stream_interaction_created_at,
                                    )
                                    if created_at is not None:
                                        continuation = (cursor, token, created_at)
                                        self.interaction_id = cursor
                                        self.continuation_token = token
                                        self.interaction_created_at = created_at
                                        self._continuation_pending = True
                                elif continuation is None:
                                    error = HydrogenFreeTierError(
                                        "Gemini requested continuation without a valid resumable cursor."
                                    )
                                    error.status_code = 503
                                    raise error
                            elif status in {"completed", "requires_action"}:
                                interaction = candidate
                            else:
                                error = HydrogenFreeTierError(
                                    "Gemini returned an incomplete Interactions response; the task remains checkpointed."
                                )
                                error.status_code = 503
                                raise error
                            break
                    if interaction is None and continuation is None:
                        error = HydrogenFreeTierError(
                            "Gemini did not complete an Interactions hop; the task remains checkpointed."
                        )
                        error.status_code = 503
                        raise error

                if continuation is not None:
                    cursor, token, created_at = continuation
                    cursor_pair = _validated_continuation_cursor(cursor, token)
                    if cursor_pair is None:
                        error = HydrogenFreeTierError(
                            "Gemini requested continuation without a valid resumable cursor."
                        )
                        error.status_code = 503
                        raise error
                    cursor, token = cursor_pair
                    self.interaction_id = cursor
                    self.continuation_token = token
                    if not interaction_cursor_is_fresh(created_at):
                        raise HydrogenFreeTierError(
                            "Google returned a continuation cursor without a trustworthy, fresh creation time or beyond the retention safety limit."
                        )
                    self.interaction_created_at = created_at
                    self._continuation_pending = True
                    kwargs.pop("input", None)
                    kwargs["previous_interaction_id"] = cursor
                    kwargs["continuation_token"] = token
            except HydrogenFreeTierError:
                if quota_event:
                    if dispatch_started:
                        interrupted_usage = (
                            hop_input if hop_usage_seen and hop_usage_known else None
                        )
                        try:
                            settle_hydrogen_free_request(quota_event, interrupted_usage)
                        except Exception:
                            if interrupted_usage is not None:
                                try:
                                    settle_hydrogen_free_request(quota_event, None)
                                except Exception:
                                    pass
                    else:
                        try:
                            release_hydrogen_free_request(quota_event)
                        except Exception:
                            pass
                raise
            except Exception as exc:
                if quota_event:
                    if dispatch_started:
                        interrupted_usage = (
                            hop_input if hop_usage_seen and hop_usage_known else None
                        )
                        try:
                            settle_hydrogen_free_request(quota_event, interrupted_usage)
                        except Exception:
                            if interrupted_usage is not None:
                                try:
                                    settle_hydrogen_free_request(quota_event, None)
                                except Exception:
                                    pass
                    else:
                        try:
                            release_hydrogen_free_request(quota_event)
                        except Exception:
                            pass

                status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
                if status is None:
                    status = _get(getattr(exc, "response", None), "status_code")
                try:
                    status = int(status)
                except (TypeError, ValueError):
                    status = None
                if status is None and isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                    status = 503
                error = HydrogenFreeTierError(
                    "The Gemini Hydrogen Free Tier request failed; no automatic retry or paid fallback was attempted."
                )
                error.status_code = status
                raise error from None

            hop_usage = hop_input if hop_usage_seen and hop_usage_known else None
            if quota_event:
                try:
                    settle_hydrogen_free_request(quota_event, hop_usage)
                except Exception:
                    # Best-effort persist unknown usage so future TPM-limited
                    # reservations fail closed rather than trust an estimate.
                    try:
                        settle_hydrogen_free_request(quota_event, None)
                    except Exception:
                        pass
                    error = HydrogenFreeTierError(
                        "Provider response was received but quota settlement could not be verified; further requests are blocked."
                    )
                    error.status_code = 503
                    raise error from None
            if hop_usage_seen:
                input_total += hop_input
                output_total += hop_output
                usage_seen = True
            if not hop_usage_known or not hop_usage_seen:
                usage_known = False

        incoming = input_total if usage_seen and usage_known else None
        outgoing = output_total if usage_seen and usage_known else None
        identifier = _get(interaction, "id")
        if not isinstance(identifier, str) or not identifier:
            raise HydrogenFreeTierError("Google returned no continuation interaction ID.")
        self.interaction_id = identifier
        self.continuation_token = None
        self._continuation_pending = False
        created = _get(interaction, "created")
        if _valid_cursor_component(identifier, maximum=_MAX_INTERACTION_ID_LENGTH):
            self.interaction_created_at = _cursor_created_at(
                identifier, created, hop_request_started_at,
                self.interaction_id, self.interaction_created_at,
            )
        self._sent_count = len(messages)
        self._resume_pending = False

        calls = []
        for raw in (_get(interaction, "steps", []) or []):
            step = _plain(raw)
            if not isinstance(step, dict) or step.get("type") != "function_call":
                continue
            name, call_id, args = step.get("name"), step.get("id"), step.get("arguments")
            if not isinstance(name, str) or name not in allowed or not isinstance(call_id, str) or not isinstance(args, dict):
                raise HydrogenFreeTierError("Google returned an unauthorized or malformed function call.")
            safe_tool_result(args)
            self._call_names[call_id] = name
            calls.append(SimpleNamespace(
                id=call_id,
                function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
            ))

        output = "".join(streamed_text) or (_get(interaction, "output_text", "") or "")
        assert_safe_text(output, label="model output")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=CompatMessage(output, calls))],
            usage=SimpleNamespace(prompt_tokens=incoming, completion_tokens=outgoing),
            interaction_id=identifier, status=_get(interaction, "status"),
        )

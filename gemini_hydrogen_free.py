"""Policy-gated Gemini 4 Hydrogen Standard Free Tier developer adapter.

Uses Google's official GenAI SDK and Interactions API. No paid inference, fallback,
server-side Code Execution, Search grounding or Maps grounding is enabled here.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from datetime import datetime, timezone, timedelta
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

from coding_cursor import (
    MAX_CONTINUATION_TOKEN_LENGTH as _MAX_CONTINUATION_TOKEN_LENGTH,
    MAX_INTERACTION_ID_LENGTH as _MAX_INTERACTION_ID_LENGTH,
    valid_cursor_component as _valid_cursor_component,
)

import httpx

MODEL_ID = "gemini-4-hydrogen"
GEMINI_MODELS = "https://generativelanguage.googleapis.com/v1beta/models"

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
class ModelAvailability:
    """Model visibility for one API key; not a billing or quota verification."""
    key_fingerprint: str
    model_available: bool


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
    """Screen task history and retain only structurally valid opaque cursors.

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
        cursor_present = any(key in item for key in cursor_fields)
        interaction_id = safe_item.pop("provider_interaction_id", None)
        created_at = safe_item.pop("provider_interaction_created_at", None)
        continuation = safe_item.pop("provider_continuation_token", None)
        continuation_pending = safe_item.pop("provider_continuation_pending", False)
        cursor_valid = True
        if cursor_present:
            cursor_valid = (
                all(key in item for key in cursor_fields)
                and _valid_cursor_component(interaction_id, maximum=_MAX_INTERACTION_ID_LENGTH)
                and _parse_interaction_created_at(created_at) is not None
                and type(continuation_pending) is bool
                and (
                    _valid_cursor_component(
                        continuation, maximum=_MAX_CONTINUATION_TOKEN_LENGTH,
                    )
                    if continuation_pending is True
                    else continuation is None or _valid_cursor_component(
                        continuation, maximum=_MAX_CONTINUATION_TOKEN_LENGTH,
                    )
                )
            )
        if cursor_present and cursor_valid:
            safe_item["provider_interaction_id"] = interaction_id
            safe_item["provider_interaction_created_at"] = created_at
            safe_item["provider_continuation_token"] = continuation
            safe_item["provider_continuation_pending"] = continuation_pending
        safe_for_dlp = {
            key: value for key, value in safe_item.items()
            if key not in cursor_fields
        }
        screened.append(safe_for_dlp)
        recovered.append(safe_item)
    safe_tool_result(screened)
    history[:] = recovered
    return history


def verify_free_tier_model(api_key, *, http_get=None):
    """Confirm the documented Free Tier model is visible to this Gemini API key.

    Pricing comes from Google's published Free Tier table. This read-only model
    listing does not attempt to impersonate a Cloud administrator or infer
    billing/quota state from unavailable APIs. The local coding UI asks the
    operator to use an AI Studio Free Tier project with Cloud Billing disabled.
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise HydrogenFreeTierError("A Gemini API key is required.")

    fingerprint = hashlib.sha256(api_key.encode("utf-8")).hexdigest()
    raw_get = http_get or httpx.get
    page_token = None
    available = False
    try:
        for _ in range(20):
            params = {"pageSize": 100}
            if page_token:
                params["pageToken"] = page_token
            response = raw_get(
                GEMINI_MODELS,
                params=params,
                headers={"x-goog-api-key": api_key},
                timeout=15,
                follow_redirects=False,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("models", []), list):
                raise HydrogenFreeTierError("Google returned an invalid model list.")
            available = available or any(
                (model.get("baseModelId") or str(model.get("name", "")).removeprefix("models/")) == MODEL_ID
                and "generateContent" in (model.get("supportedGenerationMethods") or [])
                for model in payload.get("models", [])
                if isinstance(model, dict)
            )
            page_token = payload.get("nextPageToken")
            if page_token is not None and (not isinstance(page_token, str) or not page_token):
                raise HydrogenFreeTierError("Google returned an invalid model-list page token.")
            if available or not page_token:
                break
    except HydrogenFreeTierError:
        raise
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        suffix = f" (HTTP {status})" if isinstance(status, int) else ""
        raise HydrogenFreeTierError("Gemini API model discovery failed" + suffix + ".") from None

    if not available:
        raise HydrogenFreeTierError("Gemini 4 Hydrogen is not listed for this API key.")
    return ModelAvailability(fingerprint, True)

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
                 previous_interaction_created_at=None, client=None, verifier=verify_free_tier_model,
                 initial_verification=None, pace=None, public_source_verifier=None):
        self.api_key = api_key
        self._client, self._verifier = client, verifier
        self._pace = pace or time.sleep
        self._public_source_verifier = public_source_verifier
        if initial_verification is None:
            initial_verification = self._verifier(api_key)
        key_fingerprint = _get(initial_verification, "key_fingerprint")
        if not isinstance(key_fingerprint, str) or not re.fullmatch(r"[a-f0-9]{64}", key_fingerprint):
            raise HydrogenFreeTierError("The Gemini Free Tier adapter could not identify its configured API key.")
        self._key_fingerprint = key_fingerprint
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

        # Google enforces the account's actual Free Tier RPM/TPM/RPD limits.
        # Frisbee keeps only conservative local one-request-per-minute pacing.
        project_id = self._key_fingerprint
        rpm_limit = input_tpm_limit = rpd_limit = None
        hop_interval = 60.0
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
                # Account quota changes are enforced by Google. Avoid inventing
                # dashboard evidence or rechecking project billing on every hop.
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
                        rpm_limit=None, input_tpm_limit=None, rpd_limit=None,
                    )
                    # The ledger checks this immutable snapshot after BEGIN
                    # IMMEDIATE, with local parsing only and no Google network calls.
                    hop_interval = max(1.0, 60.0 / rpm_limit) if rpm_limit is not None else 60.0
                    dispatch_hydrogen_free_request(
                        quota_event, rpm_limit=None,
                        input_tpm_limit=None, rpd_limit=None,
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

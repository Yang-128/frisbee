"""Policy-gated Gemini 4 Hydrogen Standard Free Tier developer adapter.

Uses Google's official GenAI SDK and Interactions API. No paid inference, fallback,
server-side Code Execution, Search grounding or Maps grounding is enabled here.
"""
from __future__ import annotations

import json
import os
import re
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
    r"(?im)^\s*(?:api[_-]?key|client[_-]?secret|password|passwd|access[_-]?token|refresh[_-]?token|private[_-]?key)\s*[:=]\s*(?![\"']?(?:dummy|fixture|placeholder|example|test[_-]))\S+",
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
}


class HydrogenFreeTierError(RuntimeError):
    """Closed-gate failure; never fall back to a different provider or model."""


@dataclass(frozen=True)
class ProjectVerification:
    project_id: str
    project_number: str
    model_available: bool
    billing_enabled: bool
    free_tier_operator_confirmed: bool


def assert_safe_text(value: str, *, label="input") -> str:
    if not isinstance(value, str) or len(value) > 500_000:
        raise HydrogenFreeTierError(f"The {label} is not valid bounded text.")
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
        parts = {p.casefold() for p in path.replace("\\", "/").split("/")}
        if parts & _SENSITIVE_PARTS or path.casefold().endswith((".pem", ".key", ".p12", ".pfx", ".env")):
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


def verify_project(api_key, *, access_token=None, http_get=None):
    """Verify API-key ownership, active project identity, no Cloud Billing and model access.

    AI Studio Free Tier entitlement and prepayment aren't exposed via an authoritative
    public API, so two exact-project operator attestations are required after checking AI Studio.
    """
    if not isinstance(api_key, str) or not api_key.strip():
        raise HydrogenFreeTierError("A Gemini API key is required.")
    project_id = os.getenv("GEMINI_HYDROGEN_PROJECT_ID", "").strip()
    if not re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project_id):
        raise HydrogenFreeTierError("Set GEMINI_HYDROGEN_PROJECT_ID to the dedicated Gemini project ID.")
    if os.getenv("FRISBEE_HYDROGEN_ADULT_PROFESSIONAL_USE", "").casefold() != "true":
        raise HydrogenFreeTierError("Adult professional developer use has not been confirmed for this local Coding Mode.")
    if os.getenv("GEMINI_HYDROGEN_FREE_TIER_CONFIRMED_PROJECT", "").strip() != project_id:
        raise HydrogenFreeTierError("Confirm this exact project shows Gemini Hydrogen Free Tier in AI Studio.")
    if os.getenv("GEMINI_HYDROGEN_NO_PREPAY_CONFIRMED_PROJECT", "").strip() != project_id:
        raise HydrogenFreeTierError("Confirm this exact project has no AI Studio prepayment or paid credits.")

    headers = {"Authorization": "Bearer " + (access_token or _access_token())}
    get = http_get or httpx.get
    try:
        key_response = get(API_KEYS_LOOKUP, params={"keyString": api_key}, headers=headers,
                           timeout=15, follow_redirects=False)
        key_response.raise_for_status()
        key_data = key_response.json()
        parent = key_data.get("parent", "") if isinstance(key_data, dict) else ""
        match = re.fullmatch(r"projects/([0-9]+)/locations/global", parent)
        if not match or not key_data.get("name"):
            raise HydrogenFreeTierError("Google did not verify the Gemini key's owning project.")
        project_number = match.group(1)

        project_response = get(RESOURCE_MANAGER + project_number, headers=headers,
                               timeout=15, follow_redirects=False)
        project_response.raise_for_status()
        project = project_response.json()
        if (not isinstance(project, dict) or project.get("projectId") != project_id
                or project.get("lifecycleState") != "ACTIVE"
                or str(project.get("projectNumber", "")) != project_number):
            raise HydrogenFreeTierError("The Gemini API key does not belong to the configured active project.")

        billing_response = get(CLOUD_BILLING + project_id + "/billingInfo", headers=headers,
                               timeout=15, follow_redirects=False)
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
            response = get(GEMINI_MODELS, params=params, headers={"x-goog-api-key": api_key},
                           timeout=15, follow_redirects=False)
            response.raise_for_status()
            payload = response.json()
            models = payload.get("models", []) if isinstance(payload, dict) else []
            available = available or any(
                (m.get("baseModelId") or str(m.get("name", "")).removeprefix("models/")) == MODEL_ID
                for m in models if isinstance(m, dict)
            )
            page_token = payload.get("nextPageToken") if isinstance(payload, dict) else None
            if available or not page_token:
                break
        if not available:
            raise HydrogenFreeTierError("Gemini 4 Hydrogen is not listed as available to the verified project.")
    except HydrogenFreeTierError:
        raise
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        detail = f" (HTTP {status})" if isinstance(status, int) else ""
        raise HydrogenFreeTierError("Google Free Tier project verification failed" + detail + ".") from None
    return ProjectVerification(project_id, project_number, True, False, True)


def _get(value, key, default=None):
    return value.get(key, default) if isinstance(value, dict) else getattr(value, key, default)


def _plain(value):
    if hasattr(value, "model_dump"):
        try:
            return value.model_dump(mode="python", exclude_none=True)
        except TypeError:
            return value.model_dump(exclude_none=True)
    return value if isinstance(value, dict) else value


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
    def __init__(self, api_key, *, previous_interaction_id=None, client=None, verifier=verify_project):
        self.api_key = api_key
        self.interaction_id = previous_interaction_id
        self._client, self._verifier = client, verifier
        self._sent_count = 0
        self._resume_pending = previous_interaction_id is not None
        self._system_instruction = None
        self._call_names = {}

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

    def create(self, messages, tools):
        verification = self._verifier(self.api_key)
        safe = []
        for item in messages:
            if item.get("role") in {"system", "user"} and isinstance(item.get("content"), str):
                assert_safe_text(item["content"], label="model context")
                safe.append(item)
        declarations = self._tools(tools)
        allowed = {x["name"] for x in declarations}
        kwargs = {"model": MODEL_ID, "tools": declarations, "store": True}
        new_messages = messages[self._sent_count:]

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
        else:
            if self._system_instruction:
                kwargs["system_instruction"] = self._system_instruction
            inputs = []
            for item in new_messages:
                if item.get("role") == "tool":
                    call_id = item.get("tool_call_id")
                    name = self._call_names.get(call_id)
                    if not name:
                        raise HydrogenFreeTierError("An unpaired function result cannot be continued.")
                    text = assert_safe_text(str(item.get("content", "")), label="tool result")
                    try:
                        result = json.loads(text)
                    except (TypeError, ValueError):
                        raise HydrogenFreeTierError("A host function result is not valid JSON.") from None
                    inputs.append({"type": "function_result", "name": name, "call_id": call_id, "result": result})
                elif item.get("role") == "user":
                    inputs.append({"type": "text", "text": assert_safe_text(str(item.get("content", "")), label="follow-up context")})
            if not inputs:
                raise HydrogenFreeTierError("No validated function result or follow-up was supplied.")
            kwargs["previous_interaction_id"] = self.interaction_id
            kwargs["input"] = inputs

        quota_event = None
        project_id = _get(verification, "project_id")
        if project_id:
            def limit(name):
                raw = os.getenv(name, "").strip()
                try:
                    number = int(raw) if raw else None
                except ValueError:
                    number = None
                return number if number is not None and number > 0 else None
            try:
                from storage import reserve_hydrogen_free_request
                quota_event = reserve_hydrogen_free_request(
                    project_id, rpm_limit=limit("GEMINI_HYDROGEN_FREE_RPM"),
                    input_tpm_limit=limit("GEMINI_HYDROGEN_FREE_INPUT_TPM"),
                    rpd_limit=limit("GEMINI_HYDROGEN_FREE_RPD"),
                )
            except Exception:
                error = HydrogenFreeTierError("The configured Free Tier quota is exhausted or cannot be verified.")
                error.status_code = 429
                raise error from None

        try:
            interaction = self._sdk().interactions.create(**kwargs)
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
            try:
                status = int(status)
            except (TypeError, ValueError):
                status = None
            if status is None and isinstance(exc, (httpx.TimeoutException, httpx.TransportError)):
                status = 503
            error = HydrogenFreeTierError("The Gemini Hydrogen Free Tier request failed; no automatic retry or paid fallback was attempted.")
            error.status_code = status
            raise error from None

        identifier = _get(interaction, "id")
        if not isinstance(identifier, str) or not identifier:
            raise HydrogenFreeTierError("Google returned no continuation interaction ID.")
        self.interaction_id = identifier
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
            self._call_names[call_id] = name
            calls.append(SimpleNamespace(
                id=call_id,
                function=SimpleNamespace(name=name, arguments=json.dumps(args, ensure_ascii=False)),
            ))

        output = _get(interaction, "output_text", "") or ""
        assert_safe_text(output, label="model output")
        usage = _get(interaction, "usage")
        incoming = _get(usage, "total_input_tokens") if usage is not None else None
        outgoing = _get(usage, "total_output_tokens") if usage is not None else None
        incoming = incoming if type(incoming) is int and incoming >= 0 else None
        outgoing = outgoing if type(outgoing) is int and outgoing >= 0 else None
        if quota_event:
            try:
                from storage import settle_hydrogen_free_request
                settle_hydrogen_free_request(quota_event, incoming)
            except Exception:
                raise HydrogenFreeTierError("Provider response was received but quota settlement failed; further requests are blocked.") from None
        return SimpleNamespace(
            choices=[SimpleNamespace(message=CompatMessage(output, calls))],
            usage=SimpleNamespace(prompt_tokens=incoming, completion_tokens=outgoing),
            interaction_id=identifier, status=_get(interaction, "status"),
        )

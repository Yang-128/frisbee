import asyncio
import copy
import hashlib
import hmac
import inspect
import os
import re
import threading
import time
import weakref
from dataclasses import dataclass, field
from datetime import date, datetime, timezone


def model_display_name(model_id, official_name=None):
    """Return a readable model name without changing its API identifier."""
    overrides = {
        "openai/gpt-oss-120b": "GPT OSS 120B",
        "openai/gpt-oss-20b": "GPT OSS 20B",
        "nvidia/nemotron-3.5-super-vl:free": "Nemotron 3.5 Super VL (Free)",
        "gemini-3.5-flash-lite": "Gemini 3.5 Flash-Lite",
        "gemini-4-hydrogen": "Gemini 4 Hydrogen",
        "gemma-4-26b-a4b-it": "Gemma 4 26B A4B IT",
    }
    if model_id in overrides:
        return overrides[model_id]
    if official_name and official_name != model_id:
        return official_name
    name = model_id.split("/")[-1].removesuffix(":free")
    name = re.sub(r"[-_]+", " ", name)
    name = re.sub(r"\b(\d+)b\b", r"\1B", name, flags=re.I)
    name = name.title()
    for old, new in (("Gpt", "GPT"), ("Oss", "OSS"), ("Vl", "VL"),
                     ("A4B", "A4B"), ("It", "IT")):
        name = re.sub(rf"\b{old}\b", new, name)
    return name

import httpx
from dotenv import load_dotenv
from runtime import ENV_FILE
from provider_configuration import (
    preference,
    is_enabled,
)
from provider_keychain import (
    KeychainError,
    keychain_supported,
    read_saved_credential,
)
from openai import BaseModel as OpenAIBaseModel, OpenAI
from custom_api_connections import (
    CustomAPIConnectionError,
    LOCK as CUSTOM_API_CONNECTION_LOCK,
    PROFILE_GENERATIONS as CUSTOM_API_CONNECTION_GENERATIONS,
    custom_api_execution_lease as _custom_api_execution_lease,
    custom_api_model_records,
    get_custom_api_connection,
    list_custom_api_connections,
)
from custom_api_transport import ValidatedHTTPTransport

load_dotenv(ENV_FILE, override=True)

DEVELOPER_ONLY_MODEL_IDS = frozenset({"gemini-4-hydrogen"})


def canonical_model_identity(model_id):
    """Normalize provider-qualified model IDs to their underlying model identity."""
    normalized = str(model_id or "").strip().casefold()
    if not normalized:
        return ""
    normalized = normalized.removeprefix("models/")
    # OpenRouter qualifies upstream model IDs (for example google/model-id)
    # and may append routing variants after a colon (for example :free).
    return normalized.rsplit("/", 1)[-1].split(":", 1)[0]


def is_developer_only_model(model_id):
    """Return whether an arbitrary alias names a model restricted to the separate developer surface."""
    return canonical_model_identity(model_id) in DEVELOPER_ONLY_MODEL_IDS

# These catalog IDs have been reported unusable for this application account.
UNAVAILABLE_GEMINI_CHAT_MODELS = {"gemini-3.8-flash", "gemini-3.7-flash"}

# Purpose-built non-chat endpoint markers. Match whole normalized tokens or
# compound endpoint names so incidental substrings do not hide general chat.
NON_CHAT_MODEL_TERMS = (
    "embedding", "whisper", "transcribe", "transcription", "tts",
    "rerank", "moderation", "guard", "safeguard", "lyria", "robotics",
    "live", "antigravity", "orpheus", "speech-generation",
    "text-to-speech", "audio-generation", "imagen", "veo",
    "computer-use", "deep-research", "customtools", "image-generation",
)


GROQ_VISION_MODELS = {
    "meta-llama/llama-4-scout-17b-16e-instruct",
    "meta-llama/llama-4-maverick-17b-128e-instruct",
    "meta-llama/llama-3.2-11b-vision-preview",
    "meta-llama/llama-3.2-90b-vision-preview",
    "qwen/qwen3.6-27b",
    "qwen/qwen3.8-27b",
    "meta-models/muse-spark-open",
}


MODELSCOPE_IMAGE_MODELS = frozenset({
    # Explicit ModelScope image-capable IDs verified against official Qwen cards:
    # Qwen4-35B-A3B and Qwen3.8-27B. The Qwen3.8 2.4T model is text-only.
    "Qwen/Qwen4-35B-A3B",
    "Qwen/Qwen3.8-27B",
})


class ModelScopeDiscoveryError(RuntimeError):
    """Safe, provider-specific failure while retrieving the account catalog."""

    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.safe_message = message


def _modelscope_metadata(model):
    extra = getattr(model, "model_extra", None)
    if isinstance(extra, dict):
        return extra
    raw = getattr(model, "__dict__", {})
    return raw if isinstance(raw, dict) else {}


def _modelscope_input_modalities(metadata):
    modalities = metadata.get("input_modalities")
    if modalities is None:
        modalities = metadata.get("modalities")
    if isinstance(modalities, dict):
        modalities = modalities.get("input") or modalities.get("inputs")
    if isinstance(modalities, (list, tuple, set)):
        return {item.strip().lower() for item in modalities if isinstance(item, str)}
    return set()


def _modelscope_capabilities(model_id, model):
    metadata = _modelscope_metadata(model)
    declared = metadata.get("capabilities")
    declared = declared if isinstance(declared, dict) else {}
    modalities = _modelscope_input_modalities(metadata)
    task = metadata.get("task") or metadata.get("pipeline_tag")
    image_tasks = {
        "image-text-to-text",
        "visual-question-answering",
        "image-to-text",
    }
    supports_image = (
        model_id in MODELSCOPE_IMAGE_MODELS
        or declared.get("image") is True
        or metadata.get("supports_image") is True
        or metadata.get("image_input") is True
        or "image" in modalities
        or (isinstance(task, str) and task.strip().lower() in image_tasks)
    )

    supported_parameters = metadata.get("supported_parameters")
    supports_tools = (
        declared.get("tools") is True
        or metadata.get("supports_tools") is True
        or metadata.get("tool_calling") is True
        or (
            isinstance(supported_parameters, (list, tuple, set))
            and "tools" in supported_parameters
        )
    )

    context_length = (
        metadata.get("context_length")
        or metadata.get("context_window")
        or getattr(model, "context_window", 0)
    )
    if type(context_length) is not int or context_length < 0:
        context_length = 0

    return {
        "text": True,
        "image": bool(supports_image),
        "tools": bool(supports_tools),
        "document": False,
    }, context_length


def _modelscope_discovery_error(error):
    response = getattr(error, "response", None)
    status = (
        getattr(error, "status_code", None)
        or getattr(response, "status_code", None)
    )
    error_name = type(error).__name__.lower()
    if status in {401, 403, 402, 429}:
        messages = {
            401: "ModelScope rejected authentication. Check the account credentials.",
            403: "ModelScope denied access to the account model catalog.",
            402: "ModelScope requires eligible account credits or model access.",
            429: "ModelScope rate-limited model discovery. Try again later.",
        }
        return ModelScopeDiscoveryError(status, messages[status])
    if isinstance(status, int) and 500 <= status <= 599:
        return ModelScopeDiscoveryError(
            status,
            f"ModelScope returned HTTP {status} while retrieving the account model catalog.",
        )
    if "timeout" in error_name:
        return ModelScopeDiscoveryError(504, "ModelScope model discovery timed out.")
    if "connection" in error_name or isinstance(error, OSError):
        return ModelScopeDiscoveryError(
            502, "Could not connect to ModelScope to retrieve the account model catalog."
        )
    return ModelScopeDiscoveryError(
        502, "ModelScope returned a malformed or unexpected model catalog."
    )




def is_non_chat_model(model_id, provider=None):
    normalized = re.sub(r"[^a-z0-9]+", "-", str(model_id or "").lower()).strip("-")
    if any(
        normalized == term or normalized.startswith(term + "-")
        or ("-" + term + "-") in ("-" + normalized + "-")
        for term in NON_CHAT_MODEL_TERMS
    ):
        return True
    # Gemini image-generation names are not text-first chat models. This exact
    # token check intentionally preserves general vision-chat models.
    return provider == "gemini" and (
        normalized.startswith("nano-banana-")
        or "-image-" in ("-" + normalized + "-")
        or normalized.endswith("-image")
    )


def is_expired_model(model):
    """Exclude models whose published retirement date has already passed."""
    expiration = model.get("expiration_date")
    if not expiration:
        return False
    try:
        expiration_day = date.fromisoformat(str(expiration)[:10])
    except ValueError:
        return False
    return expiration_day <= datetime.now(timezone.utc).date()


PROVIDERS = {
    "groq": {
        "name": "Groq",
        "api_key": "GROQ_API_KEY",
        "base_url": "https://api.groq.com/openai/v1",
        "default_model": "openai/gpt-oss-120b",
        "display_model": "GPT OSS 120B",
        "recommended": [
            "openai/gpt-oss-120b",
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-20b",
        ],
    },
    "openrouter": {
        "name": "OpenRouter",
        "api_key": "OPENROUTER_API_KEY",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": os.getenv("OPENROUTER_MODEL", ""),
        "display_model": "Nemotron 3.5 Super VL (Free)",
        "recommended": [
            "nvidia/nemotron-3-ultra-550b-a55b:free",
            "nvidia/nemotron-3.5-super-vl:free",
            "nvidia/nemotron-3.5-lightning:free",
            "google/gemma-4-31b-it:free",
            "inclusionai/ling-3.2-flash:free",
        ],
    },
    "gemini": {
        "name": "Google Gemini",
        "api_key": "GEMINI_API_KEY",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "default_model": "gemini-3.5-flash-lite",
        "display_model": "Gemini 3.5 Flash-Lite",
        "recommended": [
            "gemini-3.5-flash-lite",
            "gemini-3.6-flash",
            "gemini-3.5-flash",
            "gemini-3.1-pro-preview",
            "gemini-2.5-pro",
            "gemini-2.5-flash",
        ],
    },
}


EXTERNAL_CONNECTIONS = {
    "vercel": ("Vercel AI Gateway", "AI_GATEWAY_API_KEY", "https://ai-gateway.vercel.sh/v1",
               "https://vercel.com/docs/ai-gateway"),
    "zenmux": ("ZenMux", "ZENMUX_API_KEY", "https://zenmux.ai/api/v1",
               "https://docs.zenmux.ai/"),
    "tokenrouter": ("TokenRouter", "TOKENROUTER_API_KEY", "https://api.tokenrouter.com/v1",
                    "https://www.tokenrouter.com/docs/openclaw-setup/"),

    "kilo": ("Kilo Gateway", "KILO_API_KEY", "https://ai-gateway.kilo.ai/api/v1",
             "https://kilo.ai/docs/gateway/authentication"),
    "opencode": ("OpenCode", "OPENCODE_API_KEY", "https://opencode.ai/inference/openai/v1",
                 "https://opencode.ai/docs/console/api/inference/"),
    "modelscope": ("ModelScope", "MODELSCOPE_API_KEY", "https://api-inference.modelscope.cn/v1",
                   "https://modelscope.cn/my/myaccesstoken"),
}
for provider_id, (name, key, endpoint, guide) in EXTERNAL_CONNECTIONS.items():
    is_modelscope = provider_id == "modelscope"
    PROVIDERS[provider_id] = {
        "name": name, "api_key": key, "base_url": endpoint,
        "setup_url": guide,
        "default_model": "Qwen/Qwen4-35B-A3B" if is_modelscope else "",
        "recommended": ["Qwen/Qwen4-35B-A3B", "Qwen/Qwen3.8-27B"] if is_modelscope else [],
        "catalog_type": "available" if is_modelscope else "free",
        "show_in_provider_manager": is_modelscope,
    }


SESSION_PROVIDER_KEYS = {}
SESSION_PROVIDER_VALIDATION = {}

_model_catalog_cache = {}
_model_catalog_cache_lock = threading.RLock()
_model_catalog_cache_ttl_seconds = 90.0
_model_catalog_cache_stale_seconds = 900.0
_model_catalog_cache_max_entries = 64


@dataclass(frozen=True)
class CustomAPIExecutionSnapshot:
    """Immutable authorization and dispatch inputs for one custom profile revision."""

    provider_id: str
    profile_id: str
    profile_name: str
    generation: int
    endpoint: str
    credential: str = field(repr=False)
    selected_model: str = ""
    available: bool = False
    supports_tools: bool = False
    supports_image: bool = False
    client: object = field(default=None, repr=False, compare=False)


class StaleProviderExecutionSnapshot(RuntimeError):
    """The custom connection changed after this execution was authorized."""


def is_custom_api_provider(provider_name):
    """Return whether the provider currently resolves to a custom profile."""
    with CUSTOM_API_CONNECTION_LOCK:
        return get_custom_api_connection(provider_name) is not None


def _custom_api_client_from_snapshot(endpoint, credential):
    # Construction is local and performs no network request. The transport
    # keeps DNS pinning, TLS hostname verification, and redirect restrictions.
    return OpenAI(
        api_key=credential,
        base_url=endpoint,
        http_client=httpx.Client(
            transport=ValidatedHTTPTransport(),
            follow_redirects=False,
            trust_env=False,
        ),
        timeout=45.0,
        max_retries=0,
    )


def get_custom_api_execution_snapshot(provider_name, model_id=None):
    """Atomically bind custom profile, credential, model and capabilities.

    The lifecycle lock is held only while reading local registry/credential
    state and constructing the SDK client. No provider/network request occurs
    under the lock.
    """
    with CUSTOM_API_CONNECTION_LOCK:
        record = get_custom_api_connection(provider_name)
        if record is None:
            raise ValueError("This custom API connection was removed.")
        if not record["enabled"]:
            raise ValueError("This provider is disabled or removed.")
        credential = _provider_key_unlocked(
            provider_name,
            {
                "custom_api": True,
                "api_key": None,
                "base_url": record["base_url"],
            },
        )
        if not credential:
            raise ValueError(f"{record['name']} API key is not configured")

        selected_model = model_id or record["default_model"]
        available = selected_model in record["model_ids"]
        supports_tools = available and record["supports_tools"] is True
        supports_image = available and record["supports_image"] is True
        client = _custom_api_client_from_snapshot(
            record["base_url"], credential
        )
        return CustomAPIExecutionSnapshot(
            provider_id=provider_name,
            profile_id=record["id"],
            profile_name=record["name"],
            generation=CUSTOM_API_CONNECTION_GENERATIONS.get(provider_name, 0),
            endpoint=record["base_url"],
            credential=credential,
            selected_model=selected_model,
            available=available,
            supports_tools=supports_tools,
            supports_image=supports_image,
            client=client,
        )


def _is_openai_stream(value):
    value_type = type(value)
    return (
        value_type.__module__ in {"openai._streaming", "openai"}
        and value_type.__name__ in {"Stream", "AsyncStream"}
    )

class UnsupportedCustomAPIResponseError(TypeError):
    """An SDK operation returned an object outside the supported safe result set."""


class DuplicateCustomAPIStreamError(RuntimeError):
    """The SDK returned a cached stream that already has an application facade."""


# Returned only by borrowed-stream registration when another facade already
# owns the exact cached SDK stream object. It is distinct from invalidation.
_DUPLICATE_BORROWED_STREAM = object()
_PARENT_CONTEXT_CLOSED = object()


class CustomAPIModelScopeError(PermissionError):
    """A dispatch attempted to substitute the snapshot-selected model."""


class CustomAPIRequestError(RuntimeError):
    """Sanitized SDK failure that does not retain an SDK response or request."""

    def __init__(self, sdk_error_type, status_code=None):
        self.sdk_error_type = str(sdk_error_type)
        self.status_code = status_code if type(status_code) is int else None
        super().__init__("The custom API request failed.")


def _is_openai_response_context_manager(value):
    # Use exact SDK classes rather than module/name lookalikes. Generic
    # provider contexts may wrap similarly named response objects without
    # owning the same HTTPX response lifecycle as OpenAI's real manager.
    try:
        from openai._response import (
            AsyncResponseContextManager,
            ResponseContextManager,
        )
    except ImportError:
        return False
    return type(value) in {
        ResponseContextManager,
        AsyncResponseContextManager,
    }


def _is_openai_api_response(value):
    value_type = type(value)
    if (
        value_type.__module__ == "openai._response"
        and value_type.__name__ == "ResponseContextManager"
    ):
        return True
    return (
        value_type.__module__ in {"openai._legacy_response", "openai._response"}
        and value_type.__name__ in {"LegacyAPIResponse", "APIResponse"}
    )


def _is_openai_page(value):
    value_type = type(value)
    if not value_type.__module__.startswith("openai"):
        return False
    name = value_type.__name__.lower()
    if "page" in name or "paginator" in name:
        return True
    try:
        return callable(getattr(value, "get_next_page", None)) or callable(
            getattr(value, "iter_pages", None)
        )
    except BaseException:
        # Any object that cannot be safely classified fails closed as a page.
        return True


def _is_supported_sdk_value(value, active=None, depth=0):
    """Allow detached data values; client-bearing SDK objects fail closed."""
    if depth > 40:
        return False
    value_type = type(value)
    if value is None or value_type in (str, bytes, bool, int, float, date, datetime):
        return True
    if isinstance(value, (httpx.Response, httpx.Request)):
        return False
    if (
        value_type.__module__ == "openai._legacy_response"
        and value_type.__name__ == "HttpxBinaryResponseContent"
    ):
        return False
    if _is_openai_api_response(value) or _is_openai_page(value):
        return False

    if value_type in (list, tuple):
        active = active if active is not None else set()
        marker = id(value)
        if marker in active:
            return False
        active.add(marker)
        try:
            return all(_is_supported_sdk_value(item, active, depth + 1) for item in value)
        finally:
            active.remove(marker)

    if value_type is dict:
        active = active if active is not None else set()
        marker = id(value)
        if marker in active:
            return False
        active.add(marker)
        try:
            return all(
                type(key) is str
                and _is_supported_sdk_value(item, active, depth + 1)
                for key, item in value.items()
            )
        finally:
            active.remove(marker)

    if isinstance(value, OpenAIBaseModel):
        active = active if active is not None else set()
        marker = id(value)
        if marker in active:
            return False
        active.add(marker)
        try:
            if not all(
                isinstance(key, str)
                and _is_supported_sdk_value(item, active, depth + 1)
                for key, item in vars(value).items()
            ):
                return False
            private = getattr(value, "__pydantic_private__", None)
            extra = getattr(value, "__pydantic_extra__", None)
            if private is not None and not _is_supported_sdk_value(private, active, depth + 1):
                return False
            if extra is not None and not _is_supported_sdk_value(extra, active, depth + 1):
                return False
            return True
        except BaseException:
            return False
        finally:
            active.remove(marker)

    return False


def _safe_sdk_error_info(error):
    """Copy safe metadata without retaining the SDK exception or its response."""
    status_code = None
    try:
        value = getattr(error, "status_code", None)
        if type(value) is int:
            status_code = value
    except BaseException:
        pass
    return (type(error).__name__, status_code)


def _raise_sanitized_sdk_error(info):
    """Raise a fresh safe exception without preserving the SDK traceback."""
    error_type, status_code = info
    if error_type == "StaleProviderExecutionSnapshot":
        raise StaleProviderExecutionSnapshot(
            "The custom API connection changed before dispatch. Reload and retry."
        ) from None
    raise CustomAPIRequestError(error_type, status_code) from None


def _requested_dispatch_model(callback, args, kwargs):
    """Read keyword models directly and bind positional forms against the SDK signature."""
    if "model" in kwargs:
        return kwargs["model"]
    try:
        bound = inspect.signature(callback).bind_partial(*args, **kwargs)
    except (TypeError, ValueError):
        return None
    return bound.arguments.get("model")


def _discard_authorized_callable_state(wrapper):
    """Sever callback and authorization references before raising through a facade frame."""
    for name in (
        "_AuthorizedCallable__callback",
        "_AuthorizedCallable__authorize",
        "_AuthorizedCallable__streaming_response",
        "_AuthorizedCallable__raw_response",
        "_AuthorizedCallable__derived_resource",
        "_AuthorizedCallable__local",
        "_AuthorizedCallable__selected_model",
        "_AuthorizedCallable__model_dispatch",
    ):
        try:
            object.__setattr__(wrapper, name, None)
        except BaseException:
            pass



def _capture_sdk_call(callback, *args, **kwargs):
    """Run SDK-owned code in a short-lived frame and return metadata, never its exception."""
    try:
        return True, callback(*args, **kwargs)
    except BaseException as error:
        if _is_control_exception(error):
            return False, ("control", type(error))
        return False, ("error", _safe_sdk_error_info(error))


async def _capture_sdk_awaitable(callback, *args, **kwargs):
    """Await SDK-owned code in a short-lived frame without retaining its exception."""
    try:
        result = callback(*args, **kwargs)
        if inspect.isawaitable(result):
            result = await result
        return True, result
    except BaseException as error:
        if _is_control_exception(error):
            return False, ("control", type(error))
        return False, ("error", _safe_sdk_error_info(error))


def _raise_captured_sdk_failure(failure):
    """Raise only copied error metadata after the SDK exception handler has returned."""
    if failure is None:
        return
    kind, value = failure
    if kind == "control":
        _raise_control_exception(value)
    _raise_sanitized_sdk_error(value)


def _discard_authorized_sdk_resource_state(wrapper):
    """Sever SDK object and authorization references held by a facade before errors escape."""
    for name in (
        "_AuthorizedSDKResource__resource",
        "_AuthorizedSDKResource__authorize",
        "_AuthorizedSDKResource__streaming_response",
        "_AuthorizedSDKResource__raw_response",
        "_AuthorizedSDKResource__selected_model",
        "_AuthorizedSDKResource__resource_path",
    ):
        try:
            object.__setattr__(wrapper, name, None)
        except BaseException:
            pass

def _is_control_exception(error):
    return isinstance(error, (asyncio.CancelledError, KeyboardInterrupt, SystemExit, GeneratorExit))


def _raise_control_exception(error_type):
    raise error_type()


def _validate_safe_parse_target(args, kwargs):
    """Reject parse targets that can expose an HTTP request/response capability."""
    if args or set(kwargs) - {"to"}:
        raise TypeError("Custom API response parsing accepts only a safe parse target.")
    target = kwargs.get("to")
    if target is None:
        return
    if not isinstance(target, type):
        raise TypeError("Custom API response parsing requires a supported type target.")
    if target.__name__ in {"Response", "Request"} and target.__module__.startswith("httpx"):
        raise TypeError("Raw HTTP request and response parse targets are not exposed.")
    if issubclass(target, (httpx.Response, httpx.Request)):
        raise TypeError("Raw HTTP request and response parse targets are not exposed.")
    if target in (dict, list, str, int, float):
        return
    if issubclass(target, OpenAIBaseModel):
        return
    raise TypeError("Custom API response parsing supports only detached data-model targets.")


def _safe_parse_target_error_message(args, kwargs):
    """Return fixed local validation text, never SDK-controlled exception text."""
    if args or set(kwargs) - {"to"}:
        return "Custom API response parsing accepts only a safe parse target."
    target = kwargs.get("to")
    if target is not None and not isinstance(target, type):
        return "Custom API response parsing requires a supported type target."
    if target is not None and (
        target is httpx.Response
        or target is httpx.Request
        or (
            target.__name__ in {"Response", "Request"}
            and target.__module__.startswith("httpx")
        )
    ):
        return "Raw HTTP request and response parse targets are not exposed."
    return "Custom API response parsing requires a supported detached-data target."


def _copy_response_headers(resource):
    """Return detached header values, not an HTTPX headers/request/response object."""
    try:
        headers = getattr(resource, "headers")
        return {str(key): str(value) for key, value in headers.items()}
    except BaseException:
        return {}


def _close_sdk_response(value):
    """Close known deferred or HTTP response objects without exposing them."""
    value_type = type(value)
    if (
        value_type.__module__ == "openai._response"
        and value_type.__name__ == "AsyncResponseContextManager"
    ):
        try:
            pending = object.__getattribute__(value, "_api_request")
            if asyncio.iscoroutine(pending):
                pending.close()
        except BaseException:
            pass
        return

    if asyncio.iscoroutine(value):
        try:
            value.close()
        except BaseException:
            pass
        return

    response = None
    value_type = type(value)
    if isinstance(value, httpx.Response):
        response = value
    elif (
        value_type.__module__ == "openai._legacy_response"
        and value_type.__name__ == "HttpxBinaryResponseContent"
    ):
        try:
            response = object.__getattribute__(value, "response")
        except BaseException:
            response = None
    elif _is_openai_api_response(value):
        try:
            response = object.__getattribute__(value, "http_response")
        except BaseException:
            response = None

    if isinstance(response, httpx.Response) or (
        type(response).__name__ == "Response"
        and type(response).__module__.startswith("httpx")
    ):
        try:
            response.close()
        except BaseException:
            pass


def _close_tracked_sync_iterators(iterators, failure=None):
    """Close suspended synchronous SDK iterators without closing an active frame."""
    for iterator in iterators:
        if getattr(iterator, "gi_running", False):
            continue
        succeeded, result = _capture_sdk_call(iterator.close)
        if not succeeded and failure is None:
            failure = result
    return failure


async def _close_tracked_async_iterators(iterators, failure=None):
    """Close suspended asynchronous SDK iterators without closing an active frame."""
    for iterator in iterators:
        if getattr(iterator, "ag_running", False):
            continue
        succeeded, result = await _capture_sdk_awaitable(iterator.aclose)
        if not succeeded and failure is None:
            failure = result
    return failure


class _NoOpProviderLease:
    """Sentinel lease for a parsed stream borrowed from a response context."""

    __slots__ = ("_NoOpProviderLease__owner",)

    def __init__(self, owner):
        object.__setattr__(self, "_NoOpProviderLease__owner", owner)

    def assert_active(self):
        owner = object.__getattribute__(self, "_NoOpProviderLease__owner")
        lock = object.__getattribute__(
            owner, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            active = (
                object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_entered"
                )
                and not object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__released"
                )
                and not object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__resource_closed"
                )
                and not object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            )
        if not active:
            raise RuntimeError(
                "The streaming response context has ended; its stream is no longer usable."
            )

    def __exit__(self, exc_type=None, exc=None, traceback=None):
        return False


def _invoke_sdk_parse(resource, args, kwargs):
    """Invoke the SDK parser in a short-lived frame, without retaining its bound method."""
    return resource.parse(*args, **kwargs)


def _close_sdk_stream_resource(resource):
    """Close a synchronous SDK stream or response."""
    if resource is None:
        return
    close = getattr(resource, "close", None)
    if callable(close):
        result = close()
        if inspect.isawaitable(result):
            if inspect.iscoroutine(result):
                result.close()
            raise TypeError("An asynchronous SDK resource requires asynchronous cleanup.")
        return
    _close_sdk_response(resource)


async def _aclose_sdk_stream_resource(resource):
    """Close an SDK stream or response using its asynchronous lifecycle contract."""
    if resource is None:
        return
    for name in ("aclose", "close"):
        close = getattr(resource, name, None)
        if callable(close):
            result = close()
            if inspect.isawaitable(result):
                await result
            return
    _close_sdk_response(resource)


def _streaming_context_owns_lease(owner):
    """Check whether an entered response context still owns its response."""
    lock = object.__getattribute__(
        owner, "_AuthorizedStreamingResult__release_lock"
    )
    with lock:
        return (
            object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_managed"
            )
            and object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_entered"
            )
            and not object.__getattribute__(
                owner, "_AuthorizedStreamingResult__released"
            )
        )


class _AuthorizedStreamingParse:
    """Protected parse callable that retains only its owning application facade."""

    __slots__ = ("_AuthorizedStreamingParse__owner",)

    def __init__(self, owner):
        object.__setattr__(self, "_AuthorizedStreamingParse__owner", owner)

    def __getattribute__(self, name):
        if name.startswith("_") and name not in {"__class__", "__call__", "__repr__"}:
            object.__setattr__(self, "_AuthorizedStreamingParse__owner", None)
            self = None
            raise AttributeError("Internal streaming parse state is not exposed.") from None
        return object.__getattribute__(self, name)

    def __call__(self, *args, **kwargs):
        owner = object.__getattribute__(self, "_AuthorizedStreamingParse__owner")
        succeeded, active_result = _capture_sdk_call(
            type(owner)._ensure_active, owner
        )
        if not succeeded:
            failure = active_result
            lease = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__lease"
            )
            context_lease = isinstance(lease, _NoOpProviderLease) or (
                object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_managed"
                )
                and (
                    object.__getattribute__(
                        owner, "_AuthorizedStreamingResult__released"
                    )
                    or object.__getattribute__(
                        owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                    )
                )
            )
            self = owner = lease = active_result = None
            if failure[0] == "error" and failure[1][0] == "RuntimeError":
                message = (
                    "The streaming response context has ended; its parser is no longer usable."
                    if context_lease else
                    "The streaming execution lease has already been released."
                )
                raise RuntimeError(message) from None
            _raise_captured_sdk_failure(failure)

        valid, validation_result = _capture_sdk_call(
            _validate_safe_parse_target, args, kwargs
        )
        if not valid:
            message = _safe_parse_target_error_message(args, kwargs)
            if not _streaming_context_owns_lease(owner):
                _capture_sdk_call(type(owner)._close_resource, owner)
                _capture_sdk_call(type(owner)._release_after_operation, owner)
            self = owner = validation_result = None
            args = ()
            kwargs = {}
            raise TypeError(message) from None

        lock = object.__getattribute__(
            owner, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            resource = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__resource"
            )
            context_manager = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_manager"
            )
            context_managed = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_managed"
            )
            released = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__released"
            )
            resource_closed = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__resource_closed"
            )
            context_invalidated = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
            )
            context_manager_exiting = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_manager_exiting"
            )
            context_manager_closed = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__context_manager_closed"
            )
            # Only a real SDK response context manager owns the APIResponse
            # and its cached Stream as one lifecycle. Type-name lookalikes are
            # intentionally not promoted to parent ownership: generic test and
            # provider response contexts still require failed candidates to close.
            parent_response_context_managed = _is_openai_response_context_manager(
                context_manager
            )
            parent_resource_unavailable = (
                released or resource_closed
                or (
                    parent_response_context_managed
                    and (
                        context_invalidated or context_manager_exiting
                        or context_manager_closed
                    )
                )
            )
        context_manager = None
        if parent_resource_unavailable:
            self = owner = resource = lock = None
            args = ()
            kwargs = {}
            failure = (
                "error",
                _safe_sdk_error_info(RuntimeError(
                    "The streaming response context has ended; its stream is no longer usable."
                )),
            )
            _raise_captured_sdk_failure(failure)
        lock = None
        succeeded, parsed = _capture_sdk_call(
            _invoke_sdk_parse, resource, args, kwargs
        )
        if not succeeded:
            failure = parsed
            if not _streaming_context_owns_lease(owner):
                _capture_sdk_call(type(owner)._close_resource, owner)
                _capture_sdk_call(type(owner)._release_after_operation, owner)
            self = owner = resource = parsed = validation_result = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)

        if _is_openai_stream(parsed):
            lock = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__release_lock"
            )
            with lock:
                context_managed = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_managed"
                )
                context_entered = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_entered"
                )
                released = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__released"
                )
                context_invalidated = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
                context_manager_exiting = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_manager_exiting"
                )
                context_manager_closed = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__context_manager_closed"
                )
                context_owns_lease = (
                    context_managed and context_entered
                    and not released and not context_invalidated
                )
                parent_response_context_invalidated = (
                    parent_response_context_managed
                    and (
                        released or context_invalidated
                        or context_manager_exiting or context_manager_closed
                    )
                )
            if parent_response_context_invalidated:
                # Parsing may finish after ResponseContextManager.__exit__ has
                # started. Its parent still owns this cached Stream's response;
                # reject the result without closing or transferring it here.
                self = owner = resource = parsed = lock = None
                args = ()
                kwargs = {}
                failure = (
                    "error",
                    _safe_sdk_error_info(RuntimeError(
                        "The streaming response context has ended; its stream is no longer usable."
                    )),
                )
                _raise_captured_sdk_failure(failure)
            if context_owns_lease:
                stream = _AuthorizedStreamingResult(
                    parsed,
                    _NoOpProviderLease(owner),
                    resource_owned=not parent_response_context_managed,
                )
                registered, result = _capture_sdk_call(
                    type(owner)._register_borrowed_stream, owner, stream
                )
                if registered and result is _DUPLICATE_BORROWED_STREAM:
                    _capture_sdk_call(
                        type(stream)._discard_unpublished_duplicate, stream
                    )
                    self = owner = resource = parsed = stream = lock = None
                    args = ()
                    kwargs = {}
                    raise DuplicateCustomAPIStreamError(
                        "The SDK returned a cached stream that already has an active lifecycle facade."
                    ) from None
                if registered and result is _PARENT_CONTEXT_CLOSED:
                    _capture_sdk_call(
                        type(stream)._discard_unpublished_duplicate, stream
                    )
                    self = owner = resource = parsed = stream = lock = None
                    args = ()
                    kwargs = {}
                    failure = (
                        "error",
                        _safe_sdk_error_info(RuntimeError(
                            "The streaming response context has ended; its stream is no longer usable."
                        )),
                    )
                    _raise_captured_sdk_failure(failure)
                if not registered or not result:
                    _capture_sdk_call(type(stream)._release_lease, stream)
                    self = owner = resource = parsed = stream = lock = None
                    args = ()
                    kwargs = {}
                    raise RuntimeError(
                        "The streaming response context has ended; its stream is no longer usable."
                    ) from None
                self = owner = resource = parsed = lock = None
                return stream

            transferred, lease = _capture_sdk_call(
                type(owner)._transfer_lease, owner
            )
            if not transferred:
                failure = lease
                _close_sdk_stream_resource(parsed)
                self = owner = resource = parsed = lease = None
                args = ()
                kwargs = {}
                _raise_captured_sdk_failure(failure)
            stream = _AuthorizedStreamingResult(parsed, lease)
            self = owner = resource = parsed = lease = None
            return stream

        if not _is_supported_sdk_value(parsed):
            _close_sdk_stream_resource(parsed)
            if not _streaming_context_owns_lease(owner):
                _capture_sdk_call(type(owner)._close_resource, owner)
                _capture_sdk_call(type(owner)._release_after_operation, owner)
            self = owner = resource = parsed = None
            raise UnsupportedCustomAPIResponseError(
                "The custom API response parser returned an unsupported object."
            ) from None

        succeeded, release_result = _capture_sdk_call(
            type(owner)._release_after_operation, owner
        )
        if not succeeded:
            failure = release_result
            self = owner = resource = parsed = None
            _raise_captured_sdk_failure(failure)
        self = owner = resource = None
        return parsed


class _AuthorizedStreamingResult:
    """Lease-owning stream/response wrapper with terminal SDK-resource detachment."""

    __slots__ = (
        "_AuthorizedStreamingResult__resource",
        "_AuthorizedStreamingResult__context_manager",
        "_AuthorizedStreamingResult__lease",
        "_AuthorizedStreamingResult__context_managed",
        "_AuthorizedStreamingResult__context_manager_closed",
        "_AuthorizedStreamingResult__context_manager_exiting",
        "_AuthorizedStreamingResult__context_entered",
        "_AuthorizedStreamingResult__context_entering",
        "_AuthorizedStreamingResult__released",
        "_AuthorizedStreamingResult__release_lock",
        "_AuthorizedStreamingResult__resource_closed",
        "_AuthorizedStreamingResult__resource_owned",
        "_AuthorizedStreamingResult__borrowed_streams",
        "_AuthorizedStreamingResult__borrowed_stream_ids",
        "_AuthorizedStreamingResult__borrowed_response_ids",
        "_AuthorizedStreamingResult__borrowed_context_invalidated",
        "_AuthorizedStreamingResult__sync_iterators",
        "_AuthorizedStreamingResult__async_iterators",
        "__weakref__",
    )

    def __init__(self, resource, lease, *, context_managed=False, resource_owned=True):
        object.__setattr__(self, "_AuthorizedStreamingResult__resource", resource)
        object.__setattr__(self, "_AuthorizedStreamingResult__context_manager", resource)
        object.__setattr__(self, "_AuthorizedStreamingResult__lease", lease)
        object.__setattr__(self, "_AuthorizedStreamingResult__context_managed", bool(context_managed))
        object.__setattr__(self, "_AuthorizedStreamingResult__context_manager_closed", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__context_manager_exiting", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__context_entered", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__context_entering", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__released", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__release_lock", threading.RLock())
        object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", False)
        object.__setattr__(self, "_AuthorizedStreamingResult__resource_owned", bool(resource_owned))
        object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_streams", weakref.WeakSet())
        # Keep identities for the entire parent-context lifetime, even after a
        # child facade is closed or collected. Stream identity catches cached
        # candidates; response identity also catches distinct Streams created
        # by concurrent APIResponse.parse() cache misses over one HTTPX response.
        object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_stream_ids", set())
        # HTTPX responses can be shared by distinct Stream instances when
        # concurrent APIResponse.parse() calls both miss the SDK cache.
        object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_response_ids", set())
        object.__setattr__(
            self, "_AuthorizedStreamingResult__borrowed_context_invalidated", False
        )
        object.__setattr__(
            self, "_AuthorizedStreamingResult__sync_iterators", weakref.WeakSet()
        )
        object.__setattr__(
            self, "_AuthorizedStreamingResult__async_iterators", weakref.WeakSet()
        )

    def __getattribute__(self, name):
        if name.startswith("_") and name not in {
            "__class__", "__enter__", "__exit__", "__aenter__", "__aexit__",
            "__iter__", "__aiter__", "__repr__", "__str__",
        }:
            self = None
            raise AttributeError("Internal streaming response state is not exposed.") from None
        return object.__getattribute__(self, name)

    def __setattr__(self, name, value):
        if name.startswith("_"):
            self = None
            raise AttributeError("Internal streaming response state is immutable.") from None
        object.__setattr__(self, name, value)

    def _register_iterator(self, iterator, *, asynchronous=False):
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__resource_closed"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            ):
                return False
            name = (
                "_AuthorizedStreamingResult__async_iterators"
                if asynchronous else
                "_AuthorizedStreamingResult__sync_iterators"
            )
            registry = object.__getattribute__(self, name)
            if registry is None:
                return False
            registry.add(iterator)
            return True

    def _register_borrowed_stream(self, child):
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        resource = object.__getattribute__(
            child, "_AuthorizedStreamingResult__resource"
        )
        stream_id = id(resource)
        try:
            response = getattr(resource, "response", None)
        except Exception:
            # Preserve stream-identity-only deduplication for stream-like SDK
            # values that do not expose a readable response attribute.
            response = None
        response_id = id(response) if response is not None else None
        response = resource = None
        with lock:
            stream_ids = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_stream_ids"
            )
            response_ids = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_response_ids"
            )
            # A response may be wrapped by multiple distinct SDK Stream
            # candidates when concurrent APIResponse.parse() calls race after
            # the cache-miss check. Reserve both identities for the entire
            # parent context lifetime, independent of child lifetime.
            if (
                stream_ids is not None
                and stream_id in stream_ids
            ) or (
                response_id is not None
                and response_ids is not None
                and response_id in response_ids
            ):
                return _DUPLICATE_BORROWED_STREAM
            context_manager = object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_manager"
            )
            response_context_owns_resource = _is_openai_response_context_manager(
                context_manager
            )
            if (
                object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_manager_exiting"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_manager_closed"
                )
                or (
                    response_context_owns_resource
                    and object.__getattribute__(
                        self, "_AuthorizedStreamingResult__resource_closed"
                    )
                )
            ):
                return _PARENT_CONTEXT_CLOSED
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or not object.__getattribute__(self, "_AuthorizedStreamingResult__context_entered")
                or object.__getattribute__(self, "_AuthorizedStreamingResult__resource_closed")
                or object.__getattribute__(self, "_AuthorizedStreamingResult__borrowed_context_invalidated")
            ):
                return False
            children = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_streams"
            )
            if children is None or stream_ids is None or response_ids is None:
                return False
            # Reserve identities before publication to the weak child registry.
            stream_ids.add(stream_id)
            if response_id is not None:
                response_ids.add(response_id)
            children.add(child)
            return True

    def _discard_unpublished_duplicate(self):
        """Detach a duplicate candidate without touching its already-owned SDK stream."""
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            object.__setattr__(self, "_AuthorizedStreamingResult__released", True)
            object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", True)
            object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__context_manager", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__lease", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__context_entered", False)
            object.__setattr__(self, "_AuthorizedStreamingResult__context_entering", False)
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
            )
            object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_streams", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__sync_iterators", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__async_iterators", None)

    def _transfer_lease(self):
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            ):
                raise RuntimeError(
                    "The streaming response context cannot transfer its lease while entry is in progress."
                ) from None
            if object.__getattribute__(self, "_AuthorizedStreamingResult__released"):
                raise RuntimeError("The streaming execution lease was already released.") from None
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__context_managed")
                and object.__getattribute__(self, "_AuthorizedStreamingResult__borrowed_context_invalidated")
            ):
                raise RuntimeError(
                    "The streaming response context has ended; its lease cannot be transferred."
                ) from None
            object.__setattr__(self, "_AuthorizedStreamingResult__released", True)
            lease = object.__getattribute__(self, "_AuthorizedStreamingResult__lease")
            object.__setattr__(self, "_AuthorizedStreamingResult__lease", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__context_manager", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", True)
            object.__setattr__(self, "_AuthorizedStreamingResult__context_entered", False)
            object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_streams", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_stream_ids", None)
            object.__setattr__(self, "_AuthorizedStreamingResult__borrowed_response_ids", None)
        return lease

    def _claim_resource_for_close(self):
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            ):
                raise RuntimeError(
                    "The streaming response context cannot be closed while entry is in progress."
                ) from None
            if object.__getattribute__(self, "_AuthorizedStreamingResult__resource_closed"):
                return None
            object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", True)
            resource_owned = object.__getattribute__(
                self, "_AuthorizedStreamingResult__resource_owned"
            )
            resource = (
                object.__getattribute__(self, "_AuthorizedStreamingResult__resource")
                if resource_owned else None
            )
            object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
        return resource

    def _close_resource(self):
        resource = type(self)._claim_resource_for_close(self)
        if resource is None:
            return
        succeeded, result = _capture_sdk_call(_close_sdk_stream_resource, resource)
        self = resource = None
        if not succeeded:
            _raise_captured_sdk_failure(result)

    async def _aclose_resource(self):
        resource = type(self)._claim_resource_for_close(self)
        if resource is None:
            return
        succeeded, result = await _capture_sdk_awaitable(
            _aclose_sdk_stream_resource, resource
        )
        self = resource = None
        if not succeeded:
            _raise_captured_sdk_failure(result)

    def _invalidate_borrowed_context(self, *, resource_owned_by_parent=False):
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
            )
            if resource_owned_by_parent:
                # The parent SDK response context remains the sole owner
                # of the shared HTTP response. Detach the borrowed Stream so it
                # cannot close the response before parent cleanup completes.
                object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", True)
                object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
            entering = object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            )
        # Entry owns completion of its SDK context-manager call. It will observe
        # invalidation at publication and finish terminal cleanup itself.
        if entering:
            return None
        return type(self)._release_lease(self)

    async def _invalidate_borrowed_context_async(self, *, resource_owned_by_parent=False):
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
            )
            if resource_owned_by_parent:
                object.__setattr__(self, "_AuthorizedStreamingResult__resource_closed", True)
                object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
            entering = object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            )
        if entering:
            return None
        return await type(self)._release_lease_async(self)

    def _take_terminal_state(self):
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            ):
                raise RuntimeError(
                    "The streaming response context cannot be released while entry is in progress."
                ) from None
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__released"
            ):
                return None
            object.__setattr__(self, "_AuthorizedStreamingResult__released", True)
            lease = object.__getattribute__(
                self, "_AuthorizedStreamingResult__lease"
            )
            object.__setattr__(self, "_AuthorizedStreamingResult__lease", None)
            resource = None
            if (
                object.__getattribute__(
                    self, "_AuthorizedStreamingResult__resource_owned"
                )
                and not object.__getattribute__(
                    self, "_AuthorizedStreamingResult__resource_closed"
                )
            ):
                resource = object.__getattribute__(
                    self, "_AuthorizedStreamingResult__resource"
                )
            object.__setattr__(self, "_AuthorizedStreamingResult__resource", None)
            object.__setattr__(
                self, "_AuthorizedStreamingResult__resource_closed", True
            )
            context_manager = object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_manager"
            )
            if _is_openai_response_context_manager(context_manager):
                # All terminal paths (including explicit close) now prevent
                # parser publication from acquiring this shared SDK response.
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_manager_exiting", True
                )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__context_manager", None
            )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__context_entered", False
            )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__context_entering", False
            )
            borrowed_registry = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_streams"
            )
            children = tuple(borrowed_registry) if borrowed_registry is not None else ()
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_streams", None
            )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_stream_ids", None
            )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_response_ids", None
            )
            sync_registry = object.__getattribute__(
                self, "_AuthorizedStreamingResult__sync_iterators"
            )
            async_registry = object.__getattribute__(
                self, "_AuthorizedStreamingResult__async_iterators"
            )
            sync_iterators = tuple(sync_registry) if sync_registry is not None else ()
            async_iterators = tuple(async_registry) if async_registry is not None else ()
            object.__setattr__(
                self, "_AuthorizedStreamingResult__sync_iterators", None
            )
            object.__setattr__(
                self, "_AuthorizedStreamingResult__async_iterators", None
            )
        context_manager_closed = object.__getattribute__(
            self, "_AuthorizedStreamingResult__context_manager_closed"
        )
        context_manager_owns_resource = _is_openai_response_context_manager(
            context_manager
        )
        return (
            lease, resource, context_manager, children,
            sync_iterators, async_iterators, context_manager_closed,
            context_manager_owns_resource,
        )

    def _release_lease(self, exc_info=(None, None, None)):
        state = type(self)._take_terminal_state(self)
        if state is None:
            return
        (
            lease, resource, context_manager, children,
            sync_iterators, async_iterators, context_manager_closed,
            context_manager_owns_resource,
        ) = state
        failure = _close_tracked_sync_iterators(sync_iterators)
        for child in children:
            succeeded, result = _capture_sdk_call(
                type(child)._invalidate_borrowed_context, child,
                resource_owned_by_parent=context_manager_owns_resource,
            )
            if not succeeded and failure is None:
                failure = result
        if resource is not None and not context_manager_closed:
            succeeded, result = _capture_sdk_call(
                _close_sdk_stream_resource, resource
            )
            if not succeeded and failure is None:
                failure = result
        if lease is not None:
            succeeded, result = _capture_sdk_call(lease.__exit__, *exc_info)
            if not succeeded and failure is None:
                failure = result
        self = lease = resource = context_manager = children = None
        sync_iterators = async_iterators = state = None
        if failure is not None:
            _raise_captured_sdk_failure(failure)

    async def _release_lease_async(self, exc_info=(None, None, None)):
        state = type(self)._take_terminal_state(self)
        if state is None:
            return
        (
            lease, resource, context_manager, children,
            sync_iterators, async_iterators, context_manager_closed,
            context_manager_owns_resource,
        ) = state
        failure = _close_tracked_sync_iterators(sync_iterators)
        failure = await _close_tracked_async_iterators(
            async_iterators, failure
        )
        for child in children:
            succeeded, result = await _capture_sdk_awaitable(
                type(child)._invalidate_borrowed_context_async, child,
                resource_owned_by_parent=context_manager_owns_resource,
            )
            if not succeeded and failure is None:
                failure = result
        if resource is not None and not context_manager_closed:
            succeeded, result = await _capture_sdk_awaitable(
                _aclose_sdk_stream_resource, resource
            )
            if not succeeded and failure is None:
                failure = result
        if lease is not None:
            succeeded, result = _capture_sdk_call(lease.__exit__, *exc_info)
            if not succeeded and failure is None:
                failure = result
        self = lease = resource = context_manager = children = None
        sync_iterators = async_iterators = state = None
        if failure is not None:
            _raise_captured_sdk_failure(failure)

    def _ensure_active(self):
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            invalidated = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
            )
            released = object.__getattribute__(self, "_AuthorizedStreamingResult__released")
            resource_closed = object.__getattribute__(
                self, "_AuthorizedStreamingResult__resource_closed"
            )
            lease = object.__getattribute__(self, "_AuthorizedStreamingResult__lease")
        if invalidated:
            self = lock = lease = None
            raise RuntimeError(
                "The streaming response context has ended; its stream is no longer usable."
            ) from None
        if released or resource_closed:
            self = lock = lease = None
            raise RuntimeError(
                "The streaming execution lease has already been released."
            ) from None
        checker = getattr(lease, "assert_active", None)
        if callable(checker):
            succeeded, result = _capture_sdk_call(checker)
            if not succeeded:
                failure = result
                is_context_lease = isinstance(lease, _NoOpProviderLease)
                self = lock = lease = checker = None
                if failure[0] == "error" and failure[1][0] == "RuntimeError":
                    message = (
                        "The streaming response context has ended; its stream is no longer usable."
                        if is_context_lease else
                        "The streaming execution lease has already been released."
                    )
                    raise RuntimeError(message) from None
                _raise_captured_sdk_failure(failure)
        self = lock = lease = checker = None

    def _release_after_operation(self, exc_info=(None, None, None)):
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            context_owns_lease = (
                object.__getattribute__(self, "_AuthorizedStreamingResult__context_managed")
                and object.__getattribute__(self, "_AuthorizedStreamingResult__context_entered")
            )
        # A response context owns its response and lease until __exit__.
        if context_owns_lease:
            return None
        return type(self)._release_lease(self, exc_info)

    async def _release_after_operation_async(self, exc_info=(None, None, None)):
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            context_owns_lease = (
                object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_managed"
                )
                and object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entered"
                )
            )
        if context_owns_lease:
            return None
        return await type(self)._release_lease_async(self, exc_info)

    def __getattr__(self, name):
        if not isinstance(name, str) or name.startswith("_"):
            self = None
            raise AttributeError("Private response attributes are not exposed.") from None
        if name not in {"parse", "headers", "status_code", "request_id"}:
            self = None
            raise AttributeError(
                f"Streaming response attribute {name!r} is not exposed."
            ) from None
        type(self)._ensure_active(self)
        if name == "parse":
            wrapped = _AuthorizedStreamingParse(self)
            self = None
            return wrapped
        resource = object.__getattribute__(self, "_AuthorizedStreamingResult__resource")
        if name == "headers":
            value = _copy_response_headers(resource)
            self = resource = None
            return value
        if name in {"status_code", "request_id"}:
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                self = resource = value = None
                _raise_captured_sdk_failure(failure)
            if name == "status_code" and type(value) is not int:
                self = resource = value = None
                raise AttributeError("Streaming response status is unavailable.") from None
            if name == "request_id" and value is not None and not isinstance(value, str):
                self = resource = value = None
                raise AttributeError("Streaming response request ID is unavailable.") from None
            self = resource = None
            return value
        self = resource = None
        raise AttributeError(
            f"Streaming response attribute {name!r} is not exposed."
        ) from None

    def _enter_borrowed_context(self):
        # Serialize child entry against both child cleanup and invalidation
        # of the parent execution lease. Holding the owner's lock across the
        # final lease check and context_entered transition gives the operation
        # one atomic ordering relative to parent invalidation.
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        lease = object.__getattribute__(
            self, "_AuthorizedStreamingResult__lease"
        )

        with lock:
            if isinstance(lease, _NoOpProviderLease):
                owner = object.__getattribute__(
                    lease, "_NoOpProviderLease__owner"
                )
                owner_lock = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__release_lock"
                )
                with owner_lock:
                    type(self)._ensure_active(self)
                    if (
                        object.__getattribute__(
                            self, "_AuthorizedStreamingResult__context_entered"
                        )
                        or object.__getattribute__(
                            self, "_AuthorizedStreamingResult__context_entering"
                        )
                    ):
                        raise RuntimeError(
                            "The streaming response context cannot be entered more than once."
                        ) from None
                    object.__setattr__(
                        self, "_AuthorizedStreamingResult__context_entered", True
                    )
            else:
                type(self)._ensure_active(self)
                if (
                    object.__getattribute__(
                        self, "_AuthorizedStreamingResult__context_entered"
                    )
                    or object.__getattribute__(
                        self, "_AuthorizedStreamingResult__context_entering"
                    )
                ):
                    raise RuntimeError(
                        "The streaming response context cannot be entered more than once."
                    ) from None
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", True
                )

        return self

    def __enter__(self):
        if not object.__getattribute__(
            self, "_AuthorizedStreamingResult__resource_owned"
        ):
            type(self)._ensure_active(self)
            return type(self)._enter_borrowed_context(self)
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entered"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                )
            ):
                self = lock = None
                raise RuntimeError(
                    "The streaming response context cannot be entered more than once."
                ) from None
            object.__setattr__(
                self, "_AuthorizedStreamingResult__context_entering", True
            )

        context_manager = object.__getattribute__(
            self, "_AuthorizedStreamingResult__context_manager"
        )
        succeeded, entered = _capture_sdk_call(
            getattr, context_manager, "__enter__", None
        )
        if succeeded and callable(entered):
            succeeded, entered = _capture_sdk_call(entered)
        if not succeeded:
            failure = entered
            with lock:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", False
                )
            _capture_sdk_call(type(self)._release_lease, self)
            self = lock = context_manager = entered = None
            _raise_captured_sdk_failure(failure)

        with lock:
            publication_rejected = (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or not object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            )
            if not publication_rejected:
                if entered is not None:
                    object.__setattr__(
                        self, "_AuthorizedStreamingResult__resource", entered
                    )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", True
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
            else:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", False
                )
        if publication_rejected:
            failure = None
            resource_already_closed = object.__getattribute__(
                self, "_AuthorizedStreamingResult__resource_closed"
            )
            if (
                entered is not None and entered is not context_manager
                and not resource_already_closed
            ):
                closed, result = _capture_sdk_call(
                    _close_sdk_stream_resource, entered
                )
                if not closed:
                    failure = result
            released, result = _capture_sdk_call(type(self)._release_lease, self)
            if not released and failure is None:
                failure = result
            self = lock = context_manager = entered = None
            if failure is not None:
                _raise_captured_sdk_failure(failure)
            raise RuntimeError(
                "The streaming response context ended while entry was in progress."
            ) from None

        result = self
        self = lock = context_manager = entered = None
        return result

    def __exit__(self, exc_type, exc, traceback):
        if not object.__getattribute__(
            self, "_AuthorizedStreamingResult__resource_owned"
        ):
            lock = object.__getattribute__(
                self, "_AuthorizedStreamingResult__release_lock"
            )
            with lock:
                if object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                ):
                    raise RuntimeError(
                        "The streaming response context cannot exit while entry is in progress."
                    ) from None
                if (
                    object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                    or object.__getattribute__(self, "_AuthorizedStreamingResult__borrowed_context_invalidated")
                ):
                    return False
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
                )
            type(self)._release_lease(self, (exc_type, exc, traceback))
            return False
        primary_exception = exc is not None
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            ):
                self = lock = None
                raise RuntimeError(
                    "The streaming response context cannot exit while entry is in progress."
                ) from None
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            ):
                self = lock = None
                return False
            # Block parser completion and borrowed-child use before SDK context exit.
            # Keep context_entered true so the parent retains lease ownership until
            # the SDK manager has finished its terminal cleanup.
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
            )
            context_manager = object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_manager"
            )
            if _is_openai_response_context_manager(context_manager):
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_manager_exiting", True
                )
        succeeded, exit_method = _capture_sdk_call(
            getattr, context_manager, "__exit__", None
        )
        if succeeded and callable(exit_method):
            succeeded, result = _capture_sdk_call(
                exit_method, exc_type, exc, traceback
            )
            if not succeeded:
                failure = result
        elif succeeded:
            result = False
        else:
            failure = exit_method
        if succeeded and callable(exit_method) and _is_openai_response_context_manager(
            context_manager
        ):
            with lock:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_manager_closed", True
                )
        release_ok, release_result = _capture_sdk_call(
            type(self)._release_lease, self, (exc_type, exc, traceback)
        )
        if primary_exception and (not succeeded or not release_ok):
            self = context_manager = exit_method = result = lock = release_result = None
            return False
        if not succeeded:
            self = context_manager = exit_method = result = lock = release_result = None
            _raise_captured_sdk_failure(failure)
        if not release_ok:
            failure = release_result
            self = context_manager = exit_method = result = lock = None
            _raise_captured_sdk_failure(failure)
        self = context_manager = exit_method = lock = release_result = None
        return result

    async def __aenter__(self):
        if not object.__getattribute__(
            self, "_AuthorizedStreamingResult__resource_owned"
        ):
            type(self)._ensure_active(self)
            return type(self)._enter_borrowed_context(self)
        lock = object.__getattribute__(
            self, "_AuthorizedStreamingResult__release_lock"
        )
        with lock:
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entered"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                )
            ):
                self = lock = None
                raise RuntimeError(
                    "The streaming response context cannot be entered more than once."
                ) from None
            object.__setattr__(
                self, "_AuthorizedStreamingResult__context_entering", True
            )

        context_manager = object.__getattribute__(
            self, "_AuthorizedStreamingResult__context_manager"
        )
        succeeded, enter_method = _capture_sdk_call(
            getattr, context_manager, "__aenter__", None
        )
        if succeeded and callable(enter_method):
            succeeded, entered = await _capture_sdk_awaitable(enter_method)
        elif succeeded:
            entered = None
        else:
            entered = enter_method
        if not succeeded:
            failure = entered
            with lock:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", False
                )
            await _capture_sdk_awaitable(type(self)._release_lease_async, self)
            self = lock = context_manager = enter_method = entered = None
            _raise_captured_sdk_failure(failure)

        with lock:
            publication_rejected = (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or not object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                )
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            )
            if not publication_rejected:
                if entered is not None:
                    object.__setattr__(
                        self, "_AuthorizedStreamingResult__resource", entered
                    )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", True
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
            else:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entering", False
                )
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_entered", False
                )
        if publication_rejected:
            failure = None
            resource_already_closed = object.__getattribute__(
                self, "_AuthorizedStreamingResult__resource_closed"
            )
            if (
                entered is not None and entered is not context_manager
                and not resource_already_closed
            ):
                closed, result = await _capture_sdk_awaitable(
                    _aclose_sdk_stream_resource, entered
                )
                if not closed:
                    failure = result
            released, result = await _capture_sdk_awaitable(
                type(self)._release_lease_async, self
            )
            if not released and failure is None:
                failure = result
            self = lock = context_manager = enter_method = entered = None
            if failure is not None:
                _raise_captured_sdk_failure(failure)
            raise RuntimeError(
                "The streaming response context ended while entry was in progress."
            ) from None

        result = self
        self = lock = context_manager = enter_method = entered = None
        return result

    async def __aexit__(self, exc_type, exc, traceback):
        if not object.__getattribute__(
            self, "_AuthorizedStreamingResult__resource_owned"
        ):
            lock = object.__getattribute__(
                self, "_AuthorizedStreamingResult__release_lock"
            )
            with lock:
                if object.__getattribute__(
                    self, "_AuthorizedStreamingResult__context_entering"
                ):
                    raise RuntimeError(
                        "The streaming response context cannot exit while entry is in progress."
                    ) from None
                if (
                    object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                    or object.__getattribute__(self, "_AuthorizedStreamingResult__borrowed_context_invalidated")
                ):
                    return False
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
                )
            await type(self)._release_lease_async(
                self, (exc_type, exc, traceback)
            )
            return False
        primary_exception = exc is not None
        lock = object.__getattribute__(self, "_AuthorizedStreamingResult__release_lock")
        with lock:
            if object.__getattribute__(
                self, "_AuthorizedStreamingResult__context_entering"
            ):
                self = lock = None
                raise RuntimeError(
                    "The streaming response context cannot exit while entry is in progress."
                ) from None
            if (
                object.__getattribute__(self, "_AuthorizedStreamingResult__released")
                or object.__getattribute__(
                    self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
            ):
                self = lock = None
                return False
            # Block parser completion and borrowed-child use before SDK context exit.
            # Keep context_entered true so the parent retains lease ownership until
            # the SDK manager has finished its terminal cleanup.
            object.__setattr__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated", True
            )
        context_manager = object.__getattribute__(
            self, "_AuthorizedStreamingResult__context_manager"
        )
        succeeded, exit_method = _capture_sdk_call(
            getattr, context_manager, "__aexit__", None
        )
        if succeeded and callable(exit_method):
            succeeded, result = await _capture_sdk_awaitable(
                exit_method, exc_type, exc, traceback
            )
            if not succeeded:
                failure = result
        elif succeeded:
            result = False
        else:
            failure = exit_method
        if succeeded and callable(exit_method) and _is_openai_response_context_manager(
            context_manager
        ):
            with lock:
                object.__setattr__(
                    self, "_AuthorizedStreamingResult__context_manager_closed", True
                )
        release_ok, release_result = await _capture_sdk_awaitable(
            type(self)._release_lease_async, self, (exc_type, exc, traceback)
        )
        if primary_exception and (not succeeded or not release_ok):
            self = context_manager = exit_method = result = lock = release_result = None
            return False
        if not succeeded:
            self = context_manager = exit_method = result = lock = release_result = None
            _raise_captured_sdk_failure(failure)
        if not release_ok:
            failure = release_result
            self = context_manager = exit_method = result = lock = None
            _raise_captured_sdk_failure(failure)
        self = context_manager = exit_method = lock = release_result = None
        return result

    def __iter__(self):
        type(self)._ensure_active(self)
        iterator = type(self)._iterate_sync(self)
        registered = type(self)._register_iterator(self, iterator)
        if not registered:
            iterator.close()
            type(self)._ensure_active(self)
        return iterator

    def _iterate_sync(self):
        succeeded, active_result = _capture_sdk_call(type(self)._ensure_active, self)
        if not succeeded:
            failure = active_result
            context_invalidated = object.__getattribute__(
                self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
            )
            self = active_result = None
            if failure[0] == "error" and failure[1][0] == "RuntimeError":
                message = (
                    "The streaming response context has ended; its stream is no longer usable."
                    if context_invalidated else
                    "The streaming execution lease has already been released."
                )
                raise RuntimeError(message) from None
            _raise_captured_sdk_failure(failure)
        resource = object.__getattribute__(
            self, "_AuthorizedStreamingResult__resource"
        )
        iterator = None
        failure = None
        control_exception = None
        item = None
        try:
            iterator = iter(resource)
            while True:
                try:
                    type(self)._ensure_active(self)
                except RuntimeError:
                    invalidated = object.__getattribute__(
                        self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                    )
                    failure = ("inactive", invalidated)
                    break
                try:
                    item = next(iterator)
                except StopIteration:
                    break
                except BaseException as error:
                    if _is_control_exception(error):
                        control_exception = type(error)
                    else:
                        failure = ("error", _safe_sdk_error_info(error))
                    break
                try:
                    type(self)._ensure_active(self)
                except RuntimeError:
                    invalidated = object.__getattribute__(
                        self, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                    )
                    failure = ("inactive", invalidated)
                    break
                if not _is_supported_sdk_value(item):
                    failure = ("unsupported", None)
                    break
                yield item
                item = None
        except GeneratorExit:
            control_exception = GeneratorExit
        except BaseException as error:
            if _is_control_exception(error):
                control_exception = type(error)
            else:
                failure = ("error", _safe_sdk_error_info(error))
        finally:
            close_ok, close_result = _capture_sdk_call(
                type(self)._close_resource, self
            )
            if not close_ok:
                close_kind, close_value = close_result
                if close_kind == "control" and control_exception is None:
                    control_exception = close_value
                elif failure is None and control_exception is None:
                    failure = close_result
            release_ok, release_result = _capture_sdk_call(
                type(self)._release_after_operation, self
            )
            if not release_ok:
                release_kind, release_value = release_result
                if release_kind == "control" and control_exception is None:
                    control_exception = release_value
                elif failure is None and control_exception is None:
                    failure = release_result
            self = resource = iterator = item = None
            active_result = close_result = release_result = None
        if control_exception is not None:
            _raise_control_exception(control_exception)
        if failure is not None:
            kind, value = failure
            if kind == "inactive":
                message = (
                    "The streaming response context has ended; its stream is no longer usable."
                    if value else
                    "The streaming execution lease has already been released."
                )
                raise RuntimeError(message) from None
            if kind == "unsupported":
                raise UnsupportedCustomAPIResponseError(
                    "The custom API stream yielded an unsupported object."
                ) from None
            _raise_sanitized_sdk_error(value)

    def __aiter__(self):
        type(self)._ensure_active(self)
        owner = self

        async def iterate():
            nonlocal owner
            succeeded, active_result = _capture_sdk_call(
                type(owner)._ensure_active, owner
            )
            if not succeeded:
                failure = active_result
                context_invalidated = object.__getattribute__(
                    owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                )
                owner = active_result = None
                if failure[0] == "error" and failure[1][0] == "RuntimeError":
                    message = (
                        "The streaming response context has ended; its stream is no longer usable."
                        if context_invalidated else
                        "The streaming execution lease has already been released."
                    )
                    raise RuntimeError(message) from None
                _raise_captured_sdk_failure(failure)
            resource = object.__getattribute__(
                owner, "_AuthorizedStreamingResult__resource"
            )
            iterator = None
            failure = None
            control_exception = None
            item = None
            try:
                iterator = resource.__aiter__()
                while True:
                    try:
                        type(owner)._ensure_active(owner)
                    except RuntimeError:
                        invalidated = object.__getattribute__(
                            owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                        )
                        failure = ("inactive", invalidated)
                        break
                    succeeded, next_result = await _capture_sdk_awaitable(
                        iterator.__anext__
                    )
                    if not succeeded:
                        kind, detail = next_result
                        if kind == "control":
                            control_exception = detail
                        elif detail[0] == "StopAsyncIteration":
                            break
                        else:
                            failure = ("error", detail)
                        break
                    item = next_result
                    try:
                        type(owner)._ensure_active(owner)
                    except RuntimeError:
                        invalidated = object.__getattribute__(
                            owner, "_AuthorizedStreamingResult__borrowed_context_invalidated"
                        )
                        failure = ("inactive", invalidated)
                        break
                    if not _is_supported_sdk_value(item):
                        failure = ("unsupported", None)
                        break
                    yield item
                    item = None
            except BaseException as error:
                if _is_control_exception(error):
                    control_exception = type(error)
                else:
                    failure = ("error", _safe_sdk_error_info(error))
            finally:
                close_ok, close_result = await _capture_sdk_awaitable(
                    type(owner)._aclose_resource, owner
                )
                if not close_ok:
                    close_kind, close_value = close_result
                    if close_kind == "control" and control_exception is None:
                        control_exception = close_value
                    elif failure is None and control_exception is None:
                        failure = close_result
                release_ok, release_result = await _capture_sdk_awaitable(
                    type(owner)._release_after_operation_async, owner
                )
                if not release_ok:
                    release_kind, release_value = release_result
                    if release_kind == "control" and control_exception is None:
                        control_exception = release_value
                    elif failure is None and control_exception is None:
                        failure = release_result
                owner = resource = iterator = item = None
                active_result = next_result = close_result = release_result = None
            if control_exception is not None:
                _raise_control_exception(control_exception)
            if failure is not None:
                kind, value = failure
                if kind == "inactive":
                    message = (
                        "The streaming response context has ended; its stream is no longer usable."
                        if value else
                        "The streaming execution lease has already been released."
                    )
                    raise RuntimeError(message) from None
                if kind == "unsupported":
                    raise UnsupportedCustomAPIResponseError(
                        "The custom API stream yielded an unsupported object."
                    ) from None
                _raise_sanitized_sdk_error(value)
        iterator = iterate()
        registered = type(self)._register_iterator(
            self, iterator, asynchronous=True
        )
        if not registered:
            cleanup = iterator.aclose()
            if inspect.iscoroutine(cleanup):
                cleanup.close()
            type(self)._ensure_active(self)
        return iterator

    def close(self, exc_info=(None, None, None)):
        succeeded, result = _capture_sdk_call(type(self)._close_resource, self)
        failure = result if not succeeded else None
        release_ok, release_result = _capture_sdk_call(
            type(self)._release_after_operation, self, exc_info
        )
        if failure is None and not release_ok:
            failure = release_result
        self = result = release_result = None
        if failure is not None:
            _raise_captured_sdk_failure(failure)

    async def aclose(self, exc_info=(None, None, None)):
        succeeded, result = await _capture_sdk_awaitable(
            type(self)._aclose_resource, self
        )
        failure = result if not succeeded else None
        release_ok, release_result = await _capture_sdk_awaitable(
            type(self)._release_after_operation_async, self, exc_info
        )
        if failure is None and not release_ok:
            failure = release_result
        self = result = release_result = None
        if failure is not None:
            _raise_captured_sdk_failure(failure)

    def __del__(self):
        try:
            type(self)._release_lease(self)
        except BaseException:
            pass


class _AuthorizedRawResponse:
    """Safe parsed-response facade; never returns the SDK APIResponse/client."""

    __slots__ = (
        "_AuthorizedRawResponse__resource",
        "_AuthorizedRawResponse__lease",
        "_AuthorizedRawResponse__released",
        "_AuthorizedRawResponse__release_lock",
    )
    _SAFE_FIELDS = frozenset({"headers", "status_code", "request_id"})

    def __init__(self, resource, lease):
        object.__setattr__(self, "_AuthorizedRawResponse__resource", resource)
        object.__setattr__(self, "_AuthorizedRawResponse__lease", lease)
        object.__setattr__(self, "_AuthorizedRawResponse__released", False)
        object.__setattr__(self, "_AuthorizedRawResponse__release_lock", threading.Lock())

    def __getattribute__(self, name):
        if name.startswith("_") and name not in {"__class__", "__repr__", "__str__"}:
            self = None
            raise AttributeError("Internal raw-response state is not exposed.") from None
        return object.__getattribute__(self, name)

    def __getattr__(self, name):
        resource = object.__getattribute__(self, "_AuthorizedRawResponse__resource")
        if name == "headers":
            value = _copy_response_headers(resource)
            self = resource = None
            return value
        if name in {"status_code", "request_id"}:
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                self = resource = value = None
                _raise_captured_sdk_failure(failure)
            if name == "status_code" and type(value) is not int:
                self = resource = value = None
                raise AttributeError("Raw response status is unavailable.") from None
            if name == "request_id" and value is not None and not isinstance(value, str):
                self = resource = value = None
                raise AttributeError("Raw response request ID is unavailable.") from None
            self = resource = None
            return value
        self = resource = None
        raise AttributeError(f"Raw response attribute {name!r} is not exposed.") from None

    def _ensure_active(self):
        lock = object.__getattribute__(self, "_AuthorizedRawResponse__release_lock")
        with lock:
            released = object.__getattribute__(self, "_AuthorizedRawResponse__released")
        if released:
            self = lock = None
            raise RuntimeError("The raw-response execution lease has already been released.") from None
        self = lock = None

    def _release(self, exc_info=(None, None, None)):
        lock = object.__getattribute__(self, "_AuthorizedRawResponse__release_lock")
        with lock:
            if object.__getattribute__(self, "_AuthorizedRawResponse__released"):
                self = lock = None
                return
            object.__setattr__(self, "_AuthorizedRawResponse__released", True)
            lease = object.__getattribute__(self, "_AuthorizedRawResponse__lease")
            object.__setattr__(self, "_AuthorizedRawResponse__lease", None)
        succeeded, result = _capture_sdk_call(lease.__exit__, *exc_info)
        object.__setattr__(self, "_AuthorizedRawResponse__resource", None)
        if not succeeded:
            failure = result
            self = lock = lease = result = None
            _raise_captured_sdk_failure(failure)
        self = lock = lease = result = None

    def parse(self, *args, **kwargs):
        succeeded, active_result = _capture_sdk_call(type(self)._ensure_active, self)
        if not succeeded:
            failure = active_result
            self = active_result = None
            if failure[0] == "error" and failure[1][0] == "RuntimeError":
                raise RuntimeError(
                    "The raw-response execution lease has already been released."
                ) from None
            _raise_captured_sdk_failure(failure)

        resource = object.__getattribute__(self, "_AuthorizedRawResponse__resource")
        lease = object.__getattribute__(self, "_AuthorizedRawResponse__lease")
        valid, validation_result = _capture_sdk_call(
            _validate_safe_parse_target, args, kwargs
        )
        if not valid:
            _close_sdk_response(resource)
            _capture_sdk_call(type(self)._release, self)
            message = _safe_parse_target_error_message(args, kwargs)
            self = resource = lease = validation_result = None
            args = ()
            kwargs = {}
            raise TypeError(message) from None

        succeeded, parsed = _capture_sdk_call(resource.parse, *args, **kwargs)
        if not succeeded:
            failure = parsed
            _close_sdk_response(resource)
            _capture_sdk_call(type(self)._release, self)
            self = resource = lease = parsed = validation_result = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)

        if _is_openai_stream(parsed):
            lock = object.__getattribute__(self, "_AuthorizedRawResponse__release_lock")
            with lock:
                if object.__getattribute__(self, "_AuthorizedRawResponse__released"):
                    self = lock = resource = lease = parsed = None
                    raise RuntimeError(
                        "The raw-response execution lease was already released."
                    ) from None
                object.__setattr__(self, "_AuthorizedRawResponse__released", True)
                object.__setattr__(self, "_AuthorizedRawResponse__lease", None)
                object.__setattr__(self, "_AuthorizedRawResponse__resource", None)
            stream = _AuthorizedStreamingResult(parsed, lease)
            self = lock = resource = lease = parsed = None
            return stream

        if not _is_supported_sdk_value(parsed):
            _close_sdk_response(parsed)
            _close_sdk_response(resource)
            _capture_sdk_call(type(self)._release, self)
            self = resource = lease = parsed = None
            raise UnsupportedCustomAPIResponseError(
                "The custom API response parser returned an unsupported object."
            ) from None

        _close_sdk_response(resource)
        succeeded, release_result = _capture_sdk_call(type(self)._release, self)
        if not succeeded:
            failure = release_result
            self = resource = lease = parsed = None
            _raise_captured_sdk_failure(failure)
        self = resource = lease = release_result = None
        return parsed

    def close(self):
        succeeded, active_result = _capture_sdk_call(type(self)._ensure_active, self)
        if not succeeded:
            failure = active_result
            self = active_result = None
            if failure[0] == "error" and failure[1][0] == "RuntimeError":
                raise RuntimeError(
                    "The raw-response execution lease has already been released."
                ) from None
            _raise_captured_sdk_failure(failure)

        resource = object.__getattribute__(self, "_AuthorizedRawResponse__resource")
        succeeded, close_method = _capture_sdk_call(getattr, resource, "close", None)
        if succeeded and callable(close_method):
            succeeded, result = _capture_sdk_call(close_method)
        else:
            result = close_method
        failure = result if not succeeded else None
        released, release_result = _capture_sdk_call(type(self)._release, self)
        if failure is None and not released:
            failure = release_result
        self = resource = close_method = result = release_result = None
        if failure is not None:
            _raise_captured_sdk_failure(failure)

    def __del__(self):
        try:
            lock = object.__getattribute__(
                self, "_AuthorizedRawResponse__release_lock"
            )
            with lock:
                released = object.__getattribute__(
                    self, "_AuthorizedRawResponse__released"
                )
            if not released:
                resource = object.__getattribute__(
                    self, "_AuthorizedRawResponse__resource"
                )
                _close_sdk_response(resource)
        except BaseException:
            pass
        finally:
            try:
                type(self)._release(self)
            except BaseException:
                pass


class _AuthorizedCallable:
    """Callable SDK operation with lifecycle admission and hidden bound method."""

    __slots__ = (
        "_AuthorizedCallable__callback",
        "_AuthorizedCallable__authorize",
        "_AuthorizedCallable__streaming_response",
        "_AuthorizedCallable__raw_response",
        "_AuthorizedCallable__derived_resource",
        "_AuthorizedCallable__local",
        "_AuthorizedCallable__selected_model",
        "_AuthorizedCallable__model_dispatch",
    )

    def __init__(
        self, callback, authorize, *, streaming_response=False,
        raw_response=False, derived_resource=False, local=False,
        selected_model=None, model_dispatch=False,
    ):
        object.__setattr__(self, "_AuthorizedCallable__callback", callback)
        object.__setattr__(self, "_AuthorizedCallable__authorize", authorize)
        object.__setattr__(self, "_AuthorizedCallable__streaming_response", streaming_response)
        object.__setattr__(self, "_AuthorizedCallable__raw_response", raw_response)
        object.__setattr__(self, "_AuthorizedCallable__derived_resource", derived_resource)
        object.__setattr__(self, "_AuthorizedCallable__local", local)
        object.__setattr__(self, "_AuthorizedCallable__selected_model", selected_model)
        object.__setattr__(self, "_AuthorizedCallable__model_dispatch", model_dispatch)

    def __getattribute__(self, name):
        if name.startswith("_") and name not in {"__class__", "__call__", "__repr__", "__str__"}:
            self = None
            raise AttributeError("Internal provider operation state is not exposed.") from None
        return object.__getattribute__(self, name)

    def __call__(self, *args, **kwargs):
        callback = object.__getattribute__(self, "_AuthorizedCallable__callback")
        authorize = object.__getattribute__(self, "_AuthorizedCallable__authorize")
        streaming_response = object.__getattribute__(self, "_AuthorizedCallable__streaming_response")
        raw_response = object.__getattribute__(self, "_AuthorizedCallable__raw_response")
        derived_resource = object.__getattribute__(self, "_AuthorizedCallable__derived_resource")
        local = object.__getattribute__(self, "_AuthorizedCallable__local")
        selected_model = object.__getattribute__(self, "_AuthorizedCallable__selected_model")
        model_dispatch = object.__getattribute__(self, "_AuthorizedCallable__model_dispatch")

        if derived_resource and (args or set(kwargs) - {"timeout", "max_retries"}):
            self = callback = authorize = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            raise TypeError(
                "Custom API client options may only change timeout and max_retries."
            ) from None

        requested_model = (
            _requested_dispatch_model(callback, args, kwargs)
            if model_dispatch else None
        )
        if model_dispatch and (
            type(selected_model) is not str
            or not selected_model
            or type(requested_model) is not str
            or not requested_model
            or requested_model != selected_model
        ):
            self = callback = authorize = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = requested_model = model_dispatch = None
            args = ()
            kwargs = {}
            raise CustomAPIModelScopeError(
                "Custom API dispatch must use the configured snapshot-selected model."
            ) from None

        if local:
            succeeded, value = _capture_sdk_call(callback, *args, **kwargs)
            if not succeeded:
                _discard_authorized_callable_state(self)
                self = callback = authorize = None
                streaming_response = raw_response = derived_resource = local = None
                selected_model = model_dispatch = None
                args = ()
                kwargs = {}
                _raise_captured_sdk_failure(value)
            return value

        succeeded, lease = _capture_sdk_call(authorize)
        if not succeeded:
            failure = lease
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)

        succeeded, _entered = _capture_sdk_call(lease.__enter__)
        if not succeeded:
            failure = _entered
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)
        _entered = None

        succeeded, result = _capture_sdk_call(callback, *args, **kwargs)
        if not succeeded:
            failure = result
            _capture_sdk_call(lease.__exit__, None, None, None)
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)

        if derived_resource:
            succeeded, exit_result = _capture_sdk_call(lease.__exit__, None, None, None)
            if not succeeded:
                failure = exit_result
                _discard_authorized_callable_state(self)
                self = callback = authorize = lease = result = None
                streaming_response = raw_response = derived_resource = local = None
                selected_model = model_dispatch = None
                args = ()
                kwargs = {}
                _raise_captured_sdk_failure(failure)
            wrapped = _AuthorizedSDKResource(
                result, authorize,
                streaming_response=streaming_response,
                raw_response=False, client_root=True,
                selected_model=selected_model,
            )
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            return wrapped

        if raw_response or streaming_response:
            if not _is_openai_api_response(result):
                _close_sdk_response(result)
                _capture_sdk_call(lease.__exit__, None, None, None)
                _discard_authorized_callable_state(self)
                self = callback = authorize = lease = result = None
                streaming_response = raw_response = derived_resource = local = None
                selected_model = model_dispatch = None
                args = ()
                kwargs = {}
                raise UnsupportedCustomAPIResponseError(
                    "The custom API SDK returned an unsupported raw-response object."
                ) from None

            succeeded, detached = _capture_sdk_call(
                getattr(lease, "detach_thread_ownership", lambda: None)
            )
            if not succeeded:
                failure = detached
                _close_sdk_response(result)
                _capture_sdk_call(lease.__exit__, None, None, None)
                _discard_authorized_callable_state(self)
                self = callback = authorize = lease = result = None
                streaming_response = raw_response = derived_resource = local = None
                selected_model = model_dispatch = None
                args = ()
                kwargs = {}
                _raise_captured_sdk_failure(failure)

            if raw_response:
                response = _AuthorizedRawResponse(result, lease)
            else:
                response = _AuthorizedStreamingResult(
                    result, lease, context_managed=True
                )
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            return response

        is_stream = _is_openai_stream(result)
        if is_stream:
            succeeded, detached = _capture_sdk_call(
                getattr(lease, "detach_thread_ownership", lambda: None)
            )
            if not succeeded:
                failure = detached
                _close_sdk_response(result)
                _capture_sdk_call(lease.__exit__, None, None, None)
                _discard_authorized_callable_state(self)
                self = callback = authorize = lease = result = None
                streaming_response = raw_response = derived_resource = local = None
                selected_model = model_dispatch = None
                args = ()
                kwargs = {}
                _raise_captured_sdk_failure(failure)
            stream = _AuthorizedStreamingResult(result, lease)
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            return stream

        if kwargs.get("stream") is True:
            _close_sdk_response(result)
            _capture_sdk_call(lease.__exit__, None, None, None)
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            raise UnsupportedCustomAPIResponseError(
                "The SDK did not return a recognized streaming response."
            ) from None

        if not _is_supported_sdk_value(result):
            _close_sdk_response(result)
            _capture_sdk_call(lease.__exit__, None, None, None)
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            raise UnsupportedCustomAPIResponseError(
                "The custom API SDK returned an unsupported object; the result was not exposed."
            ) from None

        succeeded, exit_result = _capture_sdk_call(lease.__exit__, None, None, None)
        if not succeeded:
            failure = exit_result
            _discard_authorized_callable_state(self)
            self = callback = authorize = lease = result = None
            streaming_response = raw_response = derived_resource = local = None
            selected_model = model_dispatch = None
            args = ()
            kwargs = {}
            _raise_captured_sdk_failure(failure)

        self = callback = authorize = lease = None
        streaming_response = raw_response = derived_resource = local = None
        selected_model = model_dispatch = None
        args = ()
        kwargs = {}
        return result


class _AuthorizedSDKResource:
    """Expose only Chat Completions operations at the SDK dispatch boundary."""

    __slots__ = (
        "_AuthorizedSDKResource__resource",
        "_AuthorizedSDKResource__authorize",
        "_AuthorizedSDKResource__streaming_response",
        "_AuthorizedSDKResource__raw_response",
        "_AuthorizedSDKResource__client_root",
        "_AuthorizedSDKResource__selected_model",
        "_AuthorizedSDKResource__resource_path",
    )

    _LOCAL_METHODS = frozenset({"close", "aclose"})
    _RESOURCE_CHILDREN = {
        (): frozenset({"chat"}),
        ("chat",): frozenset({"completions"}),
        ("chat", "completions"): frozenset({
            "with_raw_response", "with_streaming_response",
        }),
    }
    _RESOURCE_METHODS = {
        ("chat", "completions"): frozenset({"create"}),
        ("chat", "completions", "with_raw_response"): frozenset({"create"}),
        ("chat", "completions", "with_streaming_response"): frozenset({"create"}),
    }

    def __init__(
        self, resource, authorize, *, streaming_response=False,
        raw_response=False, client_root=False, selected_model=None,
        resource_path=(),
    ):
        object.__setattr__(self, "_AuthorizedSDKResource__resource", resource)
        object.__setattr__(self, "_AuthorizedSDKResource__authorize", authorize)
        object.__setattr__(self, "_AuthorizedSDKResource__streaming_response", streaming_response)
        object.__setattr__(self, "_AuthorizedSDKResource__raw_response", raw_response)
        object.__setattr__(self, "_AuthorizedSDKResource__client_root", client_root)
        object.__setattr__(self, "_AuthorizedSDKResource__selected_model", selected_model)
        object.__setattr__(self, "_AuthorizedSDKResource__resource_path", tuple(resource_path))

    def __getattribute__(self, name):
        if name.startswith("_") and name not in {
            "__class__", "__enter__", "__exit__", "__aenter__", "__aexit__",
            "__repr__", "__str__",
        }:
            self = None
            raise AttributeError("Internal provider resource state is not exposed.") from None
        return object.__getattribute__(self, name)

    def __enter__(self):
        resource = object.__getattribute__(self, "_AuthorizedSDKResource__resource")
        succeeded, result = _capture_sdk_call(getattr, resource, "__enter__", None)
        if succeeded and callable(result):
            succeeded, result = _capture_sdk_call(result)
        if not succeeded:
            failure = result
            _discard_authorized_sdk_resource_state(self)
            self = resource = result = None
            _raise_captured_sdk_failure(failure)
        return self

    def __exit__(self, exc_type, exc, traceback):
        resource = object.__getattribute__(self, "_AuthorizedSDKResource__resource")
        succeeded, exit_method = _capture_sdk_call(getattr, resource, "__exit__", None)
        if not succeeded:
            failure = exit_method
            _discard_authorized_sdk_resource_state(self)
            self = resource = exit_method = None
            _raise_captured_sdk_failure(failure)
        if not callable(exit_method):
            self = resource = exit_method = None
            return False
        succeeded, result = _capture_sdk_call(exit_method, exc_type, exc, traceback)
        exc_type = exc = traceback = None
        if not succeeded:
            failure = result
            _discard_authorized_sdk_resource_state(self)
            self = resource = exit_method = result = None
            _raise_captured_sdk_failure(failure)
        return result

    async def __aenter__(self):
        resource = object.__getattribute__(self, "_AuthorizedSDKResource__resource")
        succeeded, enter_method = _capture_sdk_call(getattr, resource, "__aenter__", None)
        if not succeeded:
            failure = enter_method
            _discard_authorized_sdk_resource_state(self)
            self = resource = enter_method = None
            _raise_captured_sdk_failure(failure)
        if callable(enter_method):
            succeeded, result = await _capture_sdk_awaitable(enter_method)
            if not succeeded:
                failure = result
                _discard_authorized_sdk_resource_state(self)
                self = resource = enter_method = result = None
                _raise_captured_sdk_failure(failure)
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        resource = object.__getattribute__(self, "_AuthorizedSDKResource__resource")
        succeeded, exit_method = _capture_sdk_call(getattr, resource, "__aexit__", None)
        if not succeeded:
            failure = exit_method
            _discard_authorized_sdk_resource_state(self)
            self = resource = exit_method = None
            _raise_captured_sdk_failure(failure)
        if not callable(exit_method):
            self = resource = exit_method = None
            return False
        succeeded, result = await _capture_sdk_awaitable(
            exit_method, exc_type, exc, traceback
        )
        exc_type = exc = traceback = None
        if not succeeded:
            failure = result
            _discard_authorized_sdk_resource_state(self)
            self = resource = exit_method = result = None
            _raise_captured_sdk_failure(failure)
        self = resource = exit_method = None
        return result

    def __getattr__(self, name):
        resource = object.__getattribute__(self, "_AuthorizedSDKResource__resource")
        authorize = object.__getattribute__(self, "_AuthorizedSDKResource__authorize")
        streaming_response = object.__getattribute__(self, "_AuthorizedSDKResource__streaming_response")
        raw_response = object.__getattribute__(self, "_AuthorizedSDKResource__raw_response")
        client_root = object.__getattribute__(self, "_AuthorizedSDKResource__client_root")
        selected_model = object.__getattribute__(self, "_AuthorizedSDKResource__selected_model")
        resource_path = object.__getattribute__(self, "_AuthorizedSDKResource__resource_path")

        if not isinstance(name, str) or name.startswith("_"):
            self = resource = authorize = None
            raise AttributeError("Private SDK attributes are not exposed.") from None

        if client_root and resource_path == () and name in _AuthorizedSDKResource._LOCAL_METHODS:
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                _discard_authorized_sdk_resource_state(self)
                self = resource = authorize = value = None
                _raise_captured_sdk_failure(failure)
            wrapped = _AuthorizedCallable(
                value, authorize, local=True, selected_model=selected_model
            )
            self = resource = authorize = value = None
            return wrapped

        if client_root and resource_path == () and name == "with_options":
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                _discard_authorized_sdk_resource_state(self)
                self = resource = authorize = value = None
                _raise_captured_sdk_failure(failure)
            wrapped = _AuthorizedCallable(
                value, authorize, streaming_response=streaming_response,
                derived_resource=True, selected_model=selected_model,
            )
            self = resource = authorize = value = None
            return wrapped

        children = _AuthorizedSDKResource._RESOURCE_CHILDREN.get(resource_path, frozenset())
        if name in children:
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                _discard_authorized_sdk_resource_state(self)
                self = resource = authorize = value = None
                _raise_captured_sdk_failure(failure)
            wrapped = _AuthorizedSDKResource(
                value, authorize,
                streaming_response=(name == "with_streaming_response"),
                raw_response=(name == "with_raw_response"),
                selected_model=selected_model,
                resource_path=resource_path + (name,),
            )
            self = resource = authorize = value = None
            return wrapped

        operations = _AuthorizedSDKResource._RESOURCE_METHODS.get(resource_path, frozenset())
        if name in operations:
            succeeded, value = _capture_sdk_call(getattr, resource, name)
            if not succeeded:
                failure = value
                _discard_authorized_sdk_resource_state(self)
                self = resource = authorize = value = None
                _raise_captured_sdk_failure(failure)
            wrapped = _AuthorizedCallable(
                value, authorize,
                streaming_response=streaming_response,
                raw_response=raw_response,
                selected_model=selected_model,
                model_dispatch=True,
            )
            self = resource = authorize = value = None
            return wrapped

        self = resource = authorize = None
        streaming_response = raw_response = selected_model = None
        client_root = resource_path = None
        raise AttributeError(
            "Only Chat Completions create, raw-response create, streaming-response "
            "create, restricted with_options, and client cleanup are supported."
        ) from None


class _AuthorizedOpenAIClient(_AuthorizedSDKResource):
    """OpenAI SDK proxy whose public resource methods receive execution leases."""

    __slots__ = ()

    def __init__(self, client, snapshot):
        super().__init__(
            client, lambda: custom_api_execution_lease(snapshot),
            client_root=True,
            selected_model=(
                snapshot.selected_model if snapshot.available is True else None
            ),
        )


class _AuthorizedExecutionLease:
    """Lifecycle lease whose admission also validates the frozen snapshot."""

    def __init__(self, snapshot):
        self._snapshot = snapshot
        self._lease = (
            _custom_api_execution_lease(snapshot.provider_id)
            if isinstance(snapshot, CustomAPIExecutionSnapshot)
            else None
        )
        self._entered = False

    def __enter__(self):
        if self._entered:
            raise RuntimeError("A provider execution lease cannot be re-entered.")
        if self._lease is not None:
            self._lease.__enter__()
            try:
                assert_custom_api_execution_snapshot_current(self._snapshot)
            except BaseException as error:
                self._lease.__exit__(type(error), error, error.__traceback__)
                raise
        self._entered = True
        return self

    def detach_thread_ownership(self):
        detach = getattr(self._lease, "detach_thread_ownership", None)
        if callable(detach):
            detach()

    def __exit__(self, exc_type, exc, traceback):
        if not self._entered:
            return False
        self._entered = False
        if self._lease is not None:
            return self._lease.__exit__(exc_type, exc, traceback)
        return False


def custom_api_execution_lease(snapshot):
    """Admit and reauthorize one custom-profile side effect as one lease.

    Mutations acquire the exclusive profile gate before the registry lock.
    A successful admission prevents a mutation from committing until the
    caller exits this context; if a mutation wins first, snapshot validation
    fails before the side effect starts.
    """
    return _AuthorizedExecutionLease(snapshot)


def guard_custom_api_client(snapshot):
    """Wrap every SDK network-dispatch resource behind a profile lease."""
    if not isinstance(snapshot, CustomAPIExecutionSnapshot):
        raise TypeError("A custom API execution snapshot is required.")
    return _AuthorizedOpenAIClient(snapshot.client, snapshot)


def assert_custom_api_execution_snapshot_current(snapshot):
    """Reauthorize a snapshot immediately before provider/tool dispatch."""
    if not isinstance(snapshot, CustomAPIExecutionSnapshot):
        return
    with CUSTOM_API_CONNECTION_LOCK:
        record = get_custom_api_connection(snapshot.provider_id)
        if record is None or not record["enabled"]:
            raise StaleProviderExecutionSnapshot(
                "The custom API connection changed before dispatch. Reload and retry."
            )
        current_credential = _provider_key_unlocked(
            snapshot.provider_id,
            {
                "custom_api": True,
                "api_key": None,
                "base_url": record["base_url"],
            },
        )
        available = snapshot.selected_model in record["model_ids"]
        supports_tools = available and record["supports_tools"] is True
        supports_image = available and record["supports_image"] is True
        current = (
            record["id"] == snapshot.profile_id
            and record["name"] == snapshot.profile_name
            and record["base_url"] == snapshot.endpoint
            and CUSTOM_API_CONNECTION_GENERATIONS.get(snapshot.provider_id, 0)
                == snapshot.generation
            and available is snapshot.available
            and supports_tools is snapshot.supports_tools
            and supports_image is snapshot.supports_image
            and bool(current_credential)
            and hmac.compare_digest(
                current_credential.encode("utf-8"),
                snapshot.credential.encode("utf-8"),
            )
        )
        if not current:
            raise StaleProviderExecutionSnapshot(
                "The custom API connection changed before dispatch. Reload and retry."
            )

def provider_config(provider):
    """Return one normalized configuration for built-in or user-defined APIs."""
    if provider in PROVIDERS:
        return PROVIDERS[provider]
    record = get_custom_api_connection(provider)
    if not record:
        return None
    return {
        "name": record["name"],
        "api_key": None,
        "base_url": record["base_url"],
        "default_model": record["default_model"],
        "display_model": record["default_model"],
        "recommended": [record["default_model"]],
        "setup_url": None,
        "custom_api": True,
        "custom_record": record,
    }


def all_provider_configs():
    configs = dict(PROVIDERS)
    for record in list_custom_api_connections():
        configs[record["id"]] = provider_config(record["id"])
    return configs





def credential_status(provider):
    config = provider_config(provider)
    status = {"keychain_supported": keychain_supported()}
    if config is None:
        return {
            **status, "configured": False, "credential_state": "missing",
            "credential_source": "none", "can_remove_key": False,
        }

    if provider in SESSION_PROVIDER_KEYS:
        return {
            **status,
            "configured": True,
            "credential_state": SESSION_PROVIDER_VALIDATION.get(provider, "unverified"),
            "credential_source": "session",
            "can_remove_key": True,
        }

    try:
        saved = read_saved_credential(provider)
    except KeychainError:
        return {
            **status,
            "configured": False,
            "credential_state": "storage_unavailable",
            "credential_source": "keychain",
            "can_remove_key": False,
        }

    if saved:
        return {
            **status,
            "configured": True,
            "credential_state": saved["state"],
            "credential_source": "keychain",
            "can_remove_key": True,
        }

    env_name = config.get("api_key")
    configured = bool(os.getenv(env_name, "").strip()) if env_name else False
    return {
        **status,
        "configured": configured,
        "credential_state": "unverified" if configured else "missing",
        "credential_source": "environment" if configured else "none",
        "can_remove_key": False,
    }


def _provider_key_unlocked(provider, config):
    if provider in SESSION_PROVIDER_KEYS:
        return SESSION_PROVIDER_KEYS[provider]

    try:
        saved = read_saved_credential(provider)
    except KeychainError:
        return ""

    if saved:
        return saved["key"]

    if not config or not config.get("api_key"):
        return ""
    return os.getenv(config["api_key"], "").strip()


def provider_key(provider):
    config = provider_config(provider)
    if config is not None and config.get("custom_api"):
        # Pair custom credentials with the same lifecycle boundary used by
        # endpoint changes, deletion, and disconnect. A credential read must
        # never straddle a profile mutation.
        with CUSTOM_API_CONNECTION_LOCK:
            current = provider_config(provider)
            if current is None or not current.get("custom_api"):
                return ""
            return _provider_key_unlocked(provider, current)
    return _provider_key_unlocked(provider, config)


def provider_preference(provider):
    config = provider_config(provider)
    if config is not None and config.get("custom_api"):
        record = config["custom_record"]
        return {
            "mode": "enabled" if record["enabled"] else "disabled",
            "label": record["name"],
        }
    return preference(provider, PROVIDERS)


def provider_enabled(provider):
    config = provider_config(provider)
    if config is None:
        return False
    if config.get("custom_api"):
        return bool(config["custom_record"]["enabled"])
    return is_enabled(provider, PROVIDERS)


def get_provider_client(provider_name, model_id=None):
    config = provider_config(provider_name)
    if config is None:
        raise ValueError("Unsupported provider")

    if config.get("custom_api"):
        snapshot = get_custom_api_execution_snapshot(provider_name, model_id)
        if not snapshot.available:
            raise ValueError(
                "The selected model is not configured or available for this provider."
            )
        return guard_custom_api_client(snapshot)

    if not provider_enabled(provider_name):
        raise ValueError("This provider is disabled or removed.")

    api_key = provider_key(provider_name)
    if not api_key:
        raise ValueError(f"{config['name']} API key is not configured")

    if provider_name == "gemini":
        return OpenAI(
            api_key=api_key,
            base_url=config["base_url"],
            timeout=45.0,
            max_retries=0,
        )

    if provider_name in EXTERNAL_CONNECTIONS:
        return OpenAI(api_key=api_key, base_url=config["base_url"],
                      http_client=httpx.Client(follow_redirects=False), timeout=45.0)
    return OpenAI(api_key=api_key, base_url=config["base_url"])


def get_provider_model_capabilities(provider_name, model_id):
    """Resolve capabilities from the selected provider/model, never tool inventory."""
    config = provider_config(provider_name)
    if config is None or not provider_enabled(provider_name):
        return {"available": False, "tools": False, "image": False}

    if config.get("custom_api"):
        record = config["custom_record"]
        available = model_id in record["model_ids"]
        return {
            "available": available,
            "tools": bool(record["supports_tools"]) if available else False,
            "image": bool(record["supports_image"]) if available else False,
        }

    # A successful catalog is authoritative: an explicit omission rejects the
    # model. A transient metadata failure is not evidence that text inference
    # is unavailable, but it is never evidence of tool/image support.
    try:
        models = get_available_models(provider_name, strict=True)
    except ModelScopeDiscoveryError:
        # ModelScope's account-visible catalog and authentication failures are
        # semantically significant and must never be treated as generic outage.
        raise
    except Exception:
        safe_model_id = (
            isinstance(model_id, str)
            and 0 < len(model_id) <= 200
            and model_id == model_id.strip()
            and not any(ord(character) < 32 for character in model_id)
            and not is_non_chat_model(model_id, provider_name)
        )
        configured_models = {
            candidate
            for candidate in (
                config.get("default_model"),
                *(config.get("recommended") or []),
            )
            if isinstance(candidate, str) and candidate
        }
        external_gateway = (
            provider_name in EXTERNAL_CONNECTIONS
            and provider_name != "modelscope"
        )
        api_key = provider_key(provider_name)
        recently_catalogued = False
        if api_key:
            cache_key = (
                provider_name,
                hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
            )
            now = time.monotonic()
            with _model_catalog_cache_lock:
                cached = _model_catalog_cache.get(cache_key)
                recently_catalogued = bool(
                    cached
                    and cached["stale_expires_at"] > now
                    and any(item.get("id") == model_id for item in cached["models"])
                )
        if (
            safe_model_id
            and (
                model_id in configured_models
                or external_gateway
                or recently_catalogued
            )
            and api_key
        ):
            # Stale catalog membership is evidence for text availability only.
            # Never reuse stale tool/image assertions after a discovery failure.
            return {"available": True, "tools": False, "image": False}
        raise

    model = next(
        (item for item in models if item.get("id") == model_id),
        None,
    )
    if model is None:
        return {"available": False, "tools": False, "image": False}
    capabilities = model.get("capabilities") or {}
    return {
        "available": True,
        "tools": capabilities.get("tools") is True,
        "image": capabilities.get("image") is True,
    }


def get_provider_model(provider_name):
    config = provider_config(provider_name)
    if config is None:
        raise ValueError("Unsupported provider")

    if not provider_enabled(provider_name):
        raise ValueError("This provider is disabled or removed.")

    model = config["default_model"]
    if not model:
        raise ValueError(f"No model configured for {config['name']}")
    return model


def is_listed_free_chat(model):
    cost = model.get("cost") or {}
    modalities = model.get("modalities") or {}
    return (bool(re.search(r"(?:^|[-:/ ])free(?:$|[-:/ )])", model.get("id", "").lower()))
            and cost.get("input") == cost.get("output") == 0
            and "text" in modalities.get("input", []) and "text" in modalities.get("output", [])
            and model.get("status") != "deprecated"
            and not is_expired_model(model)
            and bool(model.get("tool_call"))
            and not is_non_chat_model(model.get("id")))


def external_free_models(provider):
    directory = public_catalog("https://models.dev/api.json").json()
    models = directory.get(provider, {}).get("models", {}).values()
    return [{
        "id": model["id"], "name": model.get("name") or model["id"],
        "context_length": (model.get("limit") or {}).get("context") or 0,
        "capabilities": {"text": True, "tools": bool(model.get("tool_call")),
                         "image": "image" in model["modalities"]["input"]},
        "free": True,
    } for model in models if is_listed_free_chat(model)]


def openrouter_chat_models(catalog, *, free_only=False):
    """Return every text-chat model with tools support from the OpenRouter catalog.

    Paid text models remain in the main provider picker. The optional free_only
    mode powers the separate free-model discovery view.
    """
    models = []
    zero_prices = {"0", "0.0", "0.00"}
    for model in catalog:
        architecture = model.get("architecture") or {}
        inputs = architecture.get("input_modalities") or []
        outputs = architecture.get("output_modalities") or []
        pricing = model.get("pricing") or {}
        is_free = (
            all(key in pricing and str(pricing[key]) in zero_prices
                for key in ("prompt", "completion"))
            and ("request" not in pricing or str(pricing["request"]) in zero_prices)
        )
        if (
            not model.get("id")
            or "text" not in inputs
            or "text" not in outputs
            or "tools" not in (model.get("supported_parameters") or [])
            or is_non_chat_model(model.get("id"), "openrouter")
            or model.get("status") == "deprecated"
            or is_expired_model(model)
            or (free_only and not is_free)
        ):
            continue

        # A zero-priced text model may still charge separately for image/file
        # input. Keep it as a free text model but do not advertise that modality
        # as included in the free tier.
        supports_image = (
            "image" in inputs
            and (not is_free or str(pricing.get("image", "0")) in zero_prices)
        )
        supports_document = (
            ("file" in inputs or "pdf" in inputs)
            and (not is_free or str(pricing.get("file", "0")) in zero_prices)
        )

        models.append({
            "id": model["id"],
            "name": model_display_name(model["id"], model.get("name")),
            "context_length": model.get("context_length") or 0,
            "created": model.get("created") or 0,
            "capabilities": {
                "text": True,
                "image": supports_image,
                "document": supports_document,
                "tools": True,
            },
            "free": is_free,
        })
    return models


def free_chat_models(catalog):
    """Return only zero-priced text-chat models from an OpenRouter catalogue."""
    return openrouter_chat_models(catalog, free_only=True)


FREE_TIER_PAGES = {
    "groq": "https://console.groq.com/docs/rate-limits",
    "gemini": "https://ai.google.dev/gemini-api/docs/pricing",
    "openrouter": "https://openrouter.ai/models?max_price=0",
}


def public_catalog(url, *, params=None):
    response = httpx.get(url, params=params, follow_redirects=True, timeout=15)
    response.raise_for_status()
    return response


def free_plan_ids(provider, page):
    from lxml import html

    if provider == "groq":
        root = html.fromstring(page)
        rows = root.xpath("//table[contains(., 'Free Plan Limits')]/following::table[1]//tr/td[1]")
        ids = [cell.text_content().strip() for cell in rows]
    else:
        ids = []
        for section in re.split(r"(?m)^## ", page)[1:]:
            standard = section.split('{% /tab %}', 1)[0]
            model = re.search(r"\[`([a-z0-9.-]+)`\]", standard)
            if (model and "Free Tier" in standard
                    and all(re.search(r"(?im)^ *\* " + item + r" price[^\n]*\n *\* Free of charge", standard)
                            for item in ("Input", "Output"))):
                ids.append(model[1])
    if not ids:
        raise ValueError("Free plan listing unavailable")
    return [
        model_id for model_id in dict.fromkeys(ids)
        if not is_non_chat_model(model_id, provider)
        and not is_developer_only_model(model_id)
        and (provider != "gemini" or is_supported_chat_model("gemini", model_id))
    ]


def rank_models(models, provider):
    """Prefer general-purpose agent capabilities, then provider preferences and usable context."""
    config = provider_config(provider) or {}
    preferred = config.get("recommended", [])
    def order(model):
        caps = model["capabilities"]
        return (not caps.get("tools"), not caps.get("image"),
                preferred.index(model["id"]) if model["id"] in preferred else len(preferred),
                -min(model.get("context_length") or 0, 131072),
                -(model.get("created") or 0), model["id"])
    return sorted(models, key=order)


def is_supported_chat_model(provider, model_id):
    """Use live provider catalogs, excluding non-chat and isolated-developer endpoints."""
    if not model_id or is_developer_only_model(model_id) or is_non_chat_model(model_id, provider):
        return False
    normalized = str(model_id).lower()
    if provider == "gemini":
        # Gemini 3.8/3.7 Flash are intentionally disabled for this account.
        unavailable = normalized in UNAVAILABLE_GEMINI_CHAT_MODELS
        if unavailable:
            return False
        # Gemma 4 has documented native function calling through the Gemini API.
        return normalized.startswith("gemini-") or normalized.startswith("gemma-4-")
    if provider == "groq":
        # Groq's hosted chat models support tool use. The live models endpoint
        # supplies the current account's active IDs; task-specific models above
        # are excluded by their purpose, not by a stale allowlist.
        return True
    return True


def discover_free_models(provider="openrouter"):
    config = provider_config(provider)
    if config and config.get("custom_api"):
        return get_available_models(provider)
    if provider == "modelscope":
        return get_available_models(provider, strict=True)
    if provider in EXTERNAL_CONNECTIONS:
        models = external_free_models(provider)
    elif provider == "openrouter":
        models = free_chat_models(public_catalog(
            "https://openrouter.ai/api/v1/models",
            params={"supported_parameters": "tools", "output_modalities": "text"},
        ).json()["data"])
    else:
        ids = free_plan_ids(provider, public_catalog(FREE_TIER_PAGES[provider]).text)
        ids = [model_id for model_id in ids if is_supported_chat_model(provider, model_id)]
        available = {m["id"]: m for m in get_available_models(provider, strict=True)} if provider_key(provider) else None
        models = []
        for model_id in ids:
            if available is not None and model_id not in available:
                continue
            model = available[model_id].copy() if available is not None else {
                "id": model_id,
                "name": model_display_name(model_id),
                "capabilities": {
                    "text": True,
                    "tools": True,
                    "image": provider == "gemini" or model_id in GROQ_VISION_MODELS,
                    "document": provider == "gemini",
                },
            }
            model["free_tier"] = True
            models.append(model)
    models = [model for model in models if not is_developer_only_model(model.get("id"))]
    return rank_models(models, provider)


def get_available_models(provider_name, *, strict=False):
    # ModelScope's account catalog is security- and capability-sensitive:
    # never convert an upstream failure into a successful empty list.
    strict = strict or provider_name == "modelscope"
    config = provider_config(provider_name)
    if config is None:
        raise ValueError("Unsupported provider")

    if not provider_enabled(provider_name):
        return []

    if config.get("custom_api"):
        return custom_api_model_records(config["custom_record"])

    config = config
    api_key = provider_key(provider_name)

    if not api_key:
        return []

    cache_key = (
        provider_name,
        hashlib.sha256(api_key.encode("utf-8")).hexdigest(),
    )
    now = time.monotonic()
    stale_models = None
    with _model_catalog_cache_lock:
        cached = _model_catalog_cache.get(cache_key)
        if cached and cached["expires_at"] > now:
            return copy.deepcopy(cached["models"])
        if cached and cached["stale_expires_at"] > now:
            stale_models = copy.deepcopy(cached["models"])
        elif cached:
            _model_catalog_cache.pop(cache_key, None)

    models = []

    try:
        if provider_name in EXTERNAL_CONNECTIONS and provider_name != "modelscope":
            models.extend(rank_models(external_free_models(provider_name), provider_name))
        elif provider_name in {"groq", "modelscope"}:
            client = get_provider_client(provider_name)
            available = client.models.list()
            page_data = getattr(available, "data", None)
            if not isinstance(page_data, list):
                raise ValueError("The provider catalog is not a model list.")

            model_listing = page_data
            if (
                provider_name == "modelscope"
                and getattr(available, "has_more", False) is True
                and callable(getattr(available, "auto_paging_iter", None))
            ):
                model_listing = available.auto_paging_iter()

            for model in model_listing:
                model_id = getattr(model, "id", None)
                if not isinstance(model_id, str) or not model_id.strip():
                    raise ValueError(
                        "The provider catalog contains a model without an identifier."
                    )
                if (
                    getattr(model, "active", True) is False
                    or not is_supported_chat_model(provider_name, model_id)
                ):
                    continue

                if provider_name == "groq":
                    capabilities = {
                        "text": True,
                        "image": model_id in GROQ_VISION_MODELS,
                        "tools": True,
                        "document": False,
                    }
                    context_length = getattr(model, "context_window", 0)
                else:
                    capabilities, context_length = _modelscope_capabilities(
                        model_id, model
                    )

                models.append({
                    "id": model_id,
                    "name": model_display_name(model_id),
                    "context_length": context_length,
                    "capabilities": capabilities,
                })

        elif provider_name == "openrouter":
            response = httpx.get(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {api_key}"},
                params={"supported_parameters": "tools", "output_modalities": "text"},
                timeout=30,
            )
            response.raise_for_status()

            models.extend(openrouter_chat_models(response.json()["data"]))

        elif provider_name == "gemini":
            # This application sends Chat Completions requests through Google's
            # OpenAI-compatible endpoint. Intersect that endpoint's model list
            # with the native catalogue so a native generateContent-only model
            # is not offered unless the actual app endpoint also exposes it.
            client = get_provider_client(provider_name)
            compatible_page = client.models.list()
            compatible_listing = (
                compatible_page.auto_paging_iter()
                if hasattr(compatible_page, "auto_paging_iter")
                else compatible_page
            )
            compatible_models = {
                str(model.id).removeprefix("models/")
                for model in compatible_listing
                if getattr(model, "id", None)
            }

            listed = []
            params = {"pageSize": 100}
            while True:
                response = httpx.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    headers={"x-goog-api-key": api_key}, params=params, timeout=15,
                )
                response.raise_for_status()
                page = response.json()
                listed.extend(page.get("models", []))
                token = page.get("nextPageToken")
                if not token:
                    break
                params["pageToken"] = token

            for model in listed:
                # The API documents baseModelId as the value to pass to
                # generation; name can identify a versioned resource variant.
                model_id = (
                    model.get("baseModelId")
                    or model.get("name", "").removeprefix("models/")
                )
                methods = model.get("supportedGenerationMethods", [])

                if (
                    model_id not in compatible_models
                    or "generateContent" not in methods
                    or not is_supported_chat_model("gemini", model_id)
                ):
                    continue

                # Gemini and hosted Gemma 4 support multimodal chat and
                # function calling. ListModels is the account-specific source
                # of truth for whether the model and generateContent exist.
                supports_image = True
                models.append({
                    "id": model_id,
                    "name": model_display_name(model_id, model.get("displayName")),
                    "context_length": model.get("inputTokenLimit", 0),
                    "capabilities": {
                        "text": True,
                        "image": supports_image,
                        "document": True,
                        "tools": True,
                    },
                })

    except Exception as error:
        if strict:
            if provider_name == "modelscope":
                raise _modelscope_discovery_error(error) from None
            raise
        if stale_models is not None and provider_name != "modelscope":
            return stale_models
        print(f"Model discovery failed for {provider_name}: {type(error).__name__}")
        return []

    by_id = {model["id"]: model for model in models}
    recommended = config["recommended"]

    ordered = []
    for model_id in recommended:
        if model_id in by_id:
            ordered.append(by_id.pop(model_id))

    remaining = sorted(
        by_id.values(),
        key=lambda model: (
            not model.get("free", False),
            model["name"].lower(),
        ),
    )

    result = ordered + remaining
    cached_at = time.monotonic()
    with _model_catalog_cache_lock:
        expired = [
            key for key, item in _model_catalog_cache.items()
            if item["stale_expires_at"] <= cached_at
        ]
        for key in expired:
            _model_catalog_cache.pop(key, None)
        if (
            cache_key not in _model_catalog_cache
            and len(_model_catalog_cache) >= _model_catalog_cache_max_entries
        ):
            oldest_key = min(
                _model_catalog_cache,
                key=lambda key: _model_catalog_cache[key]["stored_at"],
            )
            _model_catalog_cache.pop(oldest_key, None)
        _model_catalog_cache[cache_key] = {
            "stored_at": cached_at,
            "expires_at": cached_at + _model_catalog_cache_ttl_seconds,
            "stale_expires_at": (
                cached_at
                + _model_catalog_cache_ttl_seconds
                + _model_catalog_cache_stale_seconds
            ),
            "models": copy.deepcopy(result),
        }
    return result

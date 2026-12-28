import copy
import hashlib
import hmac
import os
import re
import threading
import time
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
from openai import OpenAI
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
    module = getattr(value_type, "__module__", "")
    class_name = getattr(value_type, "__name__", "").lower()
    return module.startswith("openai") and (
        class_name in {"stream", "asyncstream"}
        or ("stream" in class_name and callable(getattr(value, "close", None)))
    )


class _AuthorizedStreamingResult:
    """Retain an execution lease for a streamed result or response context."""

    def __init__(self, resource, lease, *, context_managed=False):
        self._resource = resource
        self._context_manager = resource
        self._lease = lease
        self._context_managed = bool(context_managed)
        self._context_entered = False
        self._released = False
        self._release_lock = threading.Lock()

    def _transfer_lease(self):
        with self._release_lock:
            if self._released:
                raise RuntimeError("The streaming execution lease was already released.")
            self._released = True
            return self._lease

    def _release_lease(self, exc_info=(None, None, None)):
        with self._release_lock:
            if self._released:
                return
            self._released = True
            lease = self._lease
        lease.__exit__(*exc_info)

    def _release_after_operation(self, exc_info=(None, None, None)):
        # A with_streaming_response lease belongs to the response context.
        # parse(), close(), and iteration must not release it before __exit__.
        with self._release_lock:
            context_owns_lease = self._context_managed and self._context_entered
        if not context_owns_lease:
            self._release_lease(exc_info)

    def __getattr__(self, name):
        if name == "close":
            return self.close
        if name == "aclose":
            return self.aclose
        if name == "parse":
            parse = getattr(self._resource, name)

            def parse_stream(*args, **kwargs):
                try:
                    parsed = parse(*args, **kwargs)
                except BaseException as error:
                    self._release_after_operation(
                        (type(error), error, error.__traceback__)
                    )
                    raise
                if _is_openai_stream(parsed):
                    # Raw-response parsing can create the SDK stream only
                    # after dispatch returns. Transfer ownership to that
                    # stream unless an entered response context owns the lease.
                    with self._release_lock:
                        context_owns_lease = (
                            self._context_managed and self._context_entered
                        )
                    if not context_owns_lease:
                        lease = self._transfer_lease()
                        return _AuthorizedStreamingResult(parsed, lease)
                self._release_after_operation()
                return parsed

            return parse_stream
        return getattr(self._resource, name)

    def __enter__(self):
        try:
            enter = getattr(self._context_manager, "__enter__", None)
            entered = enter() if callable(enter) else None
            if entered is not None:
                self._resource = entered
            with self._release_lock:
                self._context_entered = True
            return self
        except BaseException as error:
            self._release_lease((type(error), error, error.__traceback__))
            raise

    def __exit__(self, exc_type, exc, traceback):
        release_info = (exc_type, exc, traceback)
        try:
            exit_method = getattr(self._context_manager, "__exit__", None)
            return exit_method(exc_type, exc, traceback) if callable(exit_method) else False
        except BaseException as error:
            release_info = (type(error), error, error.__traceback__)
            raise
        finally:
            with self._release_lock:
                self._context_entered = False
            self._release_lease(release_info)

    async def __aenter__(self):
        try:
            enter = getattr(self._context_manager, "__aenter__", None)
            entered = await enter() if callable(enter) else None
            if entered is not None:
                self._resource = entered
            with self._release_lock:
                self._context_entered = True
            return self
        except BaseException as error:
            self._release_lease((type(error), error, error.__traceback__))
            raise

    async def __aexit__(self, exc_type, exc, traceback):
        release_info = (exc_type, exc, traceback)
        try:
            exit_method = getattr(self._context_manager, "__aexit__", None)
            return await exit_method(exc_type, exc, traceback) if callable(exit_method) else False
        except BaseException as error:
            release_info = (type(error), error, error.__traceback__)
            raise
        finally:
            with self._release_lock:
                self._context_entered = False
            self._release_lease(release_info)

    def __iter__(self):
        try:
            yield from self._resource
        except BaseException as error:
            self.close((type(error), error, error.__traceback__))
            raise
        else:
            self.close()
        finally:
            self._release_after_operation()

    def __aiter__(self):
        async def iterate():
            try:
                async for item in self._resource:
                    yield item
            except BaseException as error:
                await self.aclose((type(error), error, error.__traceback__))
                raise
            else:
                await self.aclose()
            finally:
                self._release_after_operation()
        return iterate()

    def close(self, exc_info=(None, None, None)):
        try:
            close = getattr(self._resource, "close", None)
            if callable(close):
                close()
        except BaseException as error:
            self._release_after_operation(
                (type(error), error, error.__traceback__)
            )
            raise
        else:
            self._release_after_operation(exc_info)

    async def aclose(self, exc_info=(None, None, None)):
        try:
            close = getattr(self._resource, "aclose", None)
            if callable(close):
                await close()
            else:
                sync_close = getattr(self._resource, "close", None)
                if callable(sync_close):
                    sync_close()
        except BaseException as error:
            self._release_after_operation(
                (type(error), error, error.__traceback__)
            )
            raise
        else:
            self._release_after_operation(exc_info)

    def __del__(self):
        # A caller may abandon a stream without iterating or entering its
        # response context. Once unreachable, release the gate as a fallback.
        try:
            self._release_lease()
        except BaseException:
            pass


class _AuthorizedCallable:
    def __init__(self, callback, authorize, *, streaming_response=False):
        self._callback = callback
        self._authorize = authorize
        self._streaming_response = streaming_response

    def __call__(self, *args, **kwargs):
        lease = self._authorize()
        lease.__enter__()
        try:
            result = self._callback(*args, **kwargs)
        except BaseException as error:
            lease.__exit__(type(error), error, error.__traceback__)
            raise

        try:
            sdk_stream = _is_openai_stream(result)
            raw_stream_request = kwargs.get("stream") is True
            if self._streaming_response or sdk_stream or raw_stream_request:
                detach = getattr(lease, "detach_thread_ownership", None)
                if callable(detach):
                    detach()
                return _AuthorizedStreamingResult(
                    result,
                    lease,
                    context_managed=self._streaming_response,
                )
        except BaseException as error:
            try:
                close = getattr(result, "close", None)
                if callable(close):
                    close()
            except BaseException:
                pass
            finally:
                lease.__exit__(type(error), error, error.__traceback__)
            raise
        lease.__exit__(None, None, None)
        return result


class _AuthorizedSDKResource:
    """Recursively guard SDK resource methods, not only chat.completions."""

    _SCALAR_TYPES = (str, bytes, int, float, bool, type(None), dict, list, tuple, set)
    _LOCAL_METHODS = {
        "close", "aclose", "__enter__", "__exit__", "__aenter__", "__aexit__",
    }

    def __init__(self, resource, authorize, *, streaming_response=False):
        self._resource = resource
        self._authorize = authorize
        self._streaming_response = streaming_response

    def __enter__(self):
        enter = getattr(self._resource, "__enter__", None)
        if callable(enter):
            enter()
        return self

    def __exit__(self, exc_type, exc, traceback):
        exit_method = getattr(self._resource, "__exit__", None)
        return exit_method(exc_type, exc, traceback) if callable(exit_method) else False

    async def __aenter__(self):
        enter = getattr(self._resource, "__aenter__", None)
        if callable(enter):
            await enter()
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        exit_method = getattr(self._resource, "__aexit__", None)
        return await exit_method(exc_type, exc, traceback) if callable(exit_method) else False

    def __getattr__(self, name):
        value = getattr(self._resource, name)
        if callable(value):
            # Closing a client is resource cleanup, not a provider dispatch; it
            # must remain possible even after profile revocation.
            if name in self._LOCAL_METHODS:
                return value
            if name == "with_options":
                return lambda *args, **kwargs: _AuthorizedSDKResource(
                    value(*args, **kwargs), self._authorize,
                    streaming_response=self._streaming_response,
                )
            return _AuthorizedCallable(
                value, self._authorize,
                streaming_response=self._streaming_response,
            )
        if isinstance(value, self._SCALAR_TYPES):
            return value
        # SDK resource groups (chat, completions, models, responses, raw
        # response and streaming response facades) are recursively wrapped.
        # Returned response/model objects from ordinary calls are left alone.
        module = type(value).__module__
        if module.startswith("openai") or name in {
            "with_raw_response", "with_streaming_response", "chat",
            "completions", "models", "responses",
        }:
            return _AuthorizedSDKResource(
                value, self._authorize,
                streaming_response=(name == "with_streaming_response"),
            )
        return value


class _AuthorizedOpenAIClient(_AuthorizedSDKResource):
    """OpenAI SDK proxy whose every callable resource method gets a lease."""

    def __init__(self, client, snapshot):
        self._snapshot = snapshot
        super().__init__(client, lambda: custom_api_execution_lease(snapshot))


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

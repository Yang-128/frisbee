"""User-managed OpenAI-compatible API connections.

Credentials are deliberately stored through the existing provider credential
backends; this registry contains endpoint and model metadata only.
"""
import ipaddress
import json
import os
import re
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from threading import RLock
from urllib.parse import unquote, urlsplit

from runtime import DATA_DIR


CONFIG_PATH = DATA_DIR / "custom_api_connections.json"
MAX_BYTES = 256 * 1024
MAX_CONNECTIONS = 50
LOCK = RLock()
# In-process lifecycle revisions. Provider execution snapshots bind to one
# revision; every successful profile mutation advances it while holding LOCK.
PROFILE_GENERATIONS = {}
PROTOCOL = "openai-compatible-chat-completions"


class CustomAPIConnectionError(ValueError):
    """Invalid or unavailable custom API connection metadata."""


class CustomAPIConnectionBusy(CustomAPIConnectionError):
    """A profile could not enter a lifecycle transition before its deadline."""


class _ProfileLifecycle:
    __slots__ = (
        "active_executions", "mutation_owner", "mutation_depth",
        "waiting_mutations", "waiting_executions",
    )

    def __init__(self):
        self.active_executions = 0
        self.mutation_owner = None
        self.mutation_depth = 0
        self.waiting_mutations = 0
        self.waiting_executions = 0


# Lock ordering: obtain lifecycle admission before entering LOCK. The
# condition is held only while changing counters/ownership and is released
# before acquiring LOCK. Never wait for lifecycle admission while holding
# LOCK. A registry helper nested inside an API transaction may briefly reacquire
# the condition to increment its same-thread mutation depth; that owner check
# cannot wait, and no condition holder waits for LOCK. Neither lock is held
# during provider or other network I/O.
_LIFECYCLE_CONDITION = threading.Condition(threading.RLock())
_PROFILE_LIFECYCLES = {}
_LIFECYCLE_TIMEOUT_SECONDS = 60.0
_LIFECYCLE_THREAD_STATE = threading.local()


def _lifecycle_state(connection_id):
    return _PROFILE_LIFECYCLES.setdefault(
        connection_id, _ProfileLifecycle()
    )


def _discard_idle_lifecycle_state(connection_id, state):
    """Bound gate-state memory without dropping the durable generation tombstone."""
    if (
        state.active_executions == 0
        and state.mutation_owner is None
        and state.mutation_depth == 0
        and state.waiting_mutations == 0
        and state.waiting_executions == 0
        and _PROFILE_LIFECYCLES.get(connection_id) is state
    ):
        _PROFILE_LIFECYCLES.pop(connection_id, None)


def _thread_lease_depths():
    depths = getattr(_LIFECYCLE_THREAD_STATE, "lease_depths", None)
    if depths is None:
        depths = {}
        _LIFECYCLE_THREAD_STATE.lease_depths = depths
    return depths


class _CustomAPIExecutionLease:
    """One admitted execution, detachable from its creating worker thread.

    Streaming SDK results can outlive the thread that initiated the request.
    The active-execution counter therefore belongs to this lease object, while
    thread-local depth is only a synchronous reentrancy aid and can be detached
    before a stream is returned to its consumer.
    """

    def __init__(self, connection_id, timeout=_LIFECYCLE_TIMEOUT_SECONDS):
        if not isinstance(connection_id, str) or not connection_id:
            raise ValueError("A custom API profile ID is required for execution.")
        self.connection_id = connection_id
        self.timeout = timeout
        self._entered = False
        self._state_lock = threading.Lock()
        self._thread_registered = False
        self._owner_thread = None
        self._thread_depths = None

    def __enter__(self):
        if self._entered:
            raise RuntimeError("A custom API execution lease cannot be re-entered.")

        deadline = time.monotonic() + self.timeout
        thread_id = threading.get_ident()
        depths = _thread_lease_depths()
        nested_depth = depths.get(self.connection_id, 0)

        with _LIFECYCLE_CONDITION:
            state = _lifecycle_state(self.connection_id)
            state.waiting_executions += 1
            try:
                if state.mutation_owner == thread_id:
                    raise CustomAPIConnectionBusy(
                        "Provider execution cannot start inside a profile mutation."
                    )
                while (
                    state.mutation_owner is not None
                    or (state.waiting_mutations and not nested_depth)
                ):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not _LIFECYCLE_CONDITION.wait(remaining):
                        raise CustomAPIConnectionBusy(
                            "The custom API connection is being changed. Retry shortly."
                        )
                state.active_executions += 1
                depths[self.connection_id] = nested_depth + 1
                self._owner_thread = thread_id
                self._thread_depths = depths
                self._thread_registered = True
                self._entered = True
            finally:
                state.waiting_executions -= 1
                _LIFECYCLE_CONDITION.notify_all()
                _discard_idle_lifecycle_state(self.connection_id, state)
        return self

    def detach_thread_ownership(self):
        """Detach only this lease's synchronous depth, retaining its active count."""
        with self._state_lock:
            if not self._entered or not self._thread_registered:
                return
            if threading.get_ident() != self._owner_thread:
                raise RuntimeError(
                    "An execution lease must be detached by the thread that admitted it."
                )
            depth = self._thread_depths.get(self.connection_id, 0)
            if depth <= 0:
                raise RuntimeError("Custom API execution lease thread ownership was lost.")
            if depth == 1:
                self._thread_depths.pop(self.connection_id, None)
            else:
                self._thread_depths[self.connection_id] = depth - 1
            self._thread_registered = False

    def __exit__(self, exc_type, exc, traceback):
        with self._state_lock:
            if not self._entered:
                return False
            if self._thread_registered:
                depth = self._thread_depths.get(self.connection_id, 1) - 1
                if depth:
                    self._thread_depths[self.connection_id] = depth
                else:
                    self._thread_depths.pop(self.connection_id, None)
                self._thread_registered = False
            self._entered = False

        with _LIFECYCLE_CONDITION:
            state = _lifecycle_state(self.connection_id)
            state.active_executions -= 1
            if state.active_executions < 0:
                raise RuntimeError("Custom API execution lease accounting underflow.")
            _LIFECYCLE_CONDITION.notify_all()
            _discard_idle_lifecycle_state(self.connection_id, state)
        return False


def custom_api_execution_lease(
    connection_id, *, timeout=_LIFECYCLE_TIMEOUT_SECONDS
):
    """Create a bounded, per-profile reader lease for a side effect or dispatch."""
    return _CustomAPIExecutionLease(connection_id, timeout=timeout)


@contextmanager
def custom_api_profile_mutation(
    connection_id, *, timeout=_LIFECYCLE_TIMEOUT_SECONDS
):
    """Exclusively mutate profile/credential state after active work drains.

    The writer is re-entrant for registry helpers called inside the API route's
    larger credential-plus-profile transaction. Re-entry only increments the
    current owner's depth and never waits, even when the route still owns LOCK.
    A mutation attempted by a thread that already owns an execution lease is
    rejected instead of waiting on itself. Acquisition has a finite deadline.
    """
    if not isinstance(connection_id, str) or not connection_id:
        raise ValueError("A custom API profile ID is required for mutation.")

    thread_id = threading.get_ident()
    if _thread_lease_depths().get(connection_id, 0):
        raise CustomAPIConnectionBusy(
            "A custom API execution cannot mutate its own profile."
        )

    deadline = time.monotonic() + timeout
    with _LIFECYCLE_CONDITION:
        state = _lifecycle_state(connection_id)
        if state.mutation_owner == thread_id:
            state.mutation_depth += 1
        else:
            state.waiting_mutations += 1
            # Notify observers as soon as writer intent is visible. Besides
            # making admission state observable, this prevents deterministic
            # orchestration/tests from waiting until the writer's timeout.
            _LIFECYCLE_CONDITION.notify_all()
            try:
                while (
                    state.mutation_owner is not None
                    or state.active_executions > 0
                ):
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not _LIFECYCLE_CONDITION.wait(remaining):
                        raise CustomAPIConnectionBusy(
                            "The custom API connection is busy. Retry the change shortly."
                        )
                state.mutation_owner = thread_id
                state.mutation_depth = 1
            finally:
                state.waiting_mutations -= 1
                _LIFECYCLE_CONDITION.notify_all()
                _discard_idle_lifecycle_state(connection_id, state)

    try:
        yield
    finally:
        with _LIFECYCLE_CONDITION:
            state = _lifecycle_state(connection_id)
            if state.mutation_owner != thread_id:
                raise RuntimeError("Custom API lifecycle mutation ownership was lost.")
            state.mutation_depth -= 1
            if state.mutation_depth == 0:
                state.mutation_owner = None
                _LIFECYCLE_CONDITION.notify_all()
                _discard_idle_lifecycle_state(connection_id, state)


def advance_custom_api_connection_generation(connection_id):
    """Advance the revision after a successful credential-only transaction.

    The caller must own ``custom_api_profile_mutation(connection_id)``.
    """
    with _LIFECYCLE_CONDITION:
        state = _lifecycle_state(connection_id)
        if state.mutation_owner != threading.get_ident():
            raise RuntimeError(
                "Profile generation can only advance inside its mutation lease."
            )
    with LOCK:
        PROFILE_GENERATIONS[connection_id] = (
            PROFILE_GENERATIONS.get(connection_id, 0) + 1
        )
        return PROFILE_GENERATIONS[connection_id]


class CustomAPIConnectionPersistenceError(RuntimeError):
    """A valid registry mutation could not be durably persisted."""


def new_connection_id():
    return "custom-" + str(uuid.uuid4())


def validate_base_url(value):
    if (
        not isinstance(value, str)
        or not value
        or len(value) > 2048
        or value != value.strip()
        or any(ord(character) < 33 or ord(character) > 126 for character in value)
        or "\\" in value
        or "?" in value
        or "#" in value
    ):
        raise CustomAPIConnectionError("Enter a valid HTTPS API base URL.")

    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise CustomAPIConnectionError("Enter a valid HTTPS API base URL.") from None

    if (
        parsed.scheme.lower() != "https"
        or not parsed.netloc
        or not hostname
        or "@" in parsed.netloc
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.netloc.endswith(":")
        or (port is not None and not 1 <= port <= 65535)
    ):
        raise CustomAPIConnectionError(
            "Custom API endpoints must use HTTPS without credentials, query parameters, or fragments."
        )

    host = hostname.lower()
    if host.endswith("."):
        host = host[:-1]
    if (
        not host
        or host.endswith(".")
        or ".." in host
        or host in {"localhost", "metadata"}
        or host.endswith((
            ".localhost", ".local", ".internal", ".test", ".invalid",
            ".home", ".lan",
        ))
        or "%" in host
    ):
        raise CustomAPIConnectionError(
            "Use a public HTTPS hostname for a third-party API."
        )

    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Reject common non-canonical IPv4 forms before IDNA parsing. Other
        # numeric encodings are resolved and checked again at socket connect.
        if re.fullmatch(r"(?:[0-9.]+|0[xX][0-9a-fA-F]+)", host):
            raise CustomAPIConnectionError(
                "The API hostname is not a valid public address."
            ) from None
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            raise CustomAPIConnectionError("The API hostname is invalid.") from None
        if len(ascii_host) > 253 or any(
            not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
            for label in ascii_host.split(".")
        ):
            raise CustomAPIConnectionError("The API hostname is invalid.")
        host = ascii_host
        if len(host.split(".")) < 2:
            raise CustomAPIConnectionError(
                "Use a public HTTPS hostname for a third-party API."
            )
    else:
        if (
            isinstance(address, ipaddress.IPv6Address)
            and address.ipv4_mapped is not None
        ):
            raise CustomAPIConnectionError("IPv4-mapped IPv6 addresses are not allowed.")
        if (
            not address.is_global
            or address.is_private
            or address.is_loopback
            or address.is_link_local
            or address.is_multicast
            or address.is_reserved
            or address.is_unspecified
        ):
            raise CustomAPIConnectionError(
                "Private, loopback, link-local, and reserved IP addresses are not allowed."
            )
        host = str(address)

    path = parsed.path or ""
    decoded_path = path
    for _ in range(8):
        next_path = unquote(decoded_path)
        if next_path == decoded_path:
            break
        decoded_path = next_path
    else:
        raise CustomAPIConnectionError("The API base path is invalid.")
    if (
        "\\" in decoded_path
        or any(ord(character) < 32 for character in decoded_path)
        or any(part in {".", ".."} for part in decoded_path.split("/"))
    ):
        raise CustomAPIConnectionError("The API base path is invalid.")

    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    return f"https://{authority}{path.rstrip('/')}"


def _model_ids(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 100:
        raise CustomAPIConnectionError(
            "Add between 1 and 100 model IDs, one per entry."
        )
    result = []
    for model_id in value:
        if (
            not isinstance(model_id, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", model_id)
        ):
            raise CustomAPIConnectionError("A model ID is invalid.")
        if model_id in result:
            raise CustomAPIConnectionError("Model IDs must be unique.")
        result.append(model_id)
    return result


def validate_custom_api_connection(payload):
    allowed = {
        "name", "base_url", "model_ids", "default_model",
        "supports_tools", "supports_image", "enabled",
    }
    if not isinstance(payload, dict) or set(payload) - allowed or not {
        "name", "base_url", "model_ids"
    }.issubset(payload):
        raise CustomAPIConnectionError("Invalid custom API connection settings.")

    name = payload["name"]
    if (
        not isinstance(name, str)
        or not 1 <= len(name.strip()) <= 80
        or not name.strip().isprintable()
    ):
        raise CustomAPIConnectionError("Enter a display name of 1 to 80 characters.")

    models = _model_ids(payload["model_ids"])
    default_model = payload.get("default_model") or models[0]
    if not isinstance(default_model, str) or default_model not in models:
        raise CustomAPIConnectionError("The default model must be one of the configured model IDs.")

    supports_tools = payload.get("supports_tools", False)
    supports_image = payload.get("supports_image", False)
    enabled = payload.get("enabled", True)
    if any(type(value) is not bool for value in (
        supports_tools, supports_image, enabled
    )):
        raise CustomAPIConnectionError("Model capabilities and availability must be boolean values.")

    return {
        "name": name.strip(),
        "protocol": PROTOCOL,
        "base_url": validate_base_url(payload["base_url"]),
        "model_ids": models,
        "default_model": default_model,
        "supports_tools": supports_tools,
        "supports_image": supports_image,
        "enabled": enabled,
    }


def _validate_record(record):
    required_fields = {
        "id", "name", "protocol", "base_url", "model_ids",
        "default_model", "enabled",
    }
    optional_capability_fields = {"supports_tools", "supports_image"}
    if (
        not isinstance(record, dict)
        or not required_fields.issubset(record)
        or set(record) - required_fields - optional_capability_fields
        or not isinstance(record.get("id"), str)
        or not record["id"].startswith("custom-")
    ):
        raise CustomAPIConnectionError("Saved custom API connection is invalid.")
    try:
        parsed_id = str(uuid.UUID(record["id"][7:]))
    except (ValueError, AttributeError):
        raise CustomAPIConnectionError("Saved custom API connection ID is invalid.") from None
    if parsed_id != record["id"][7:]:
        raise CustomAPIConnectionError("Saved custom API connection ID is invalid.")
    clean = validate_custom_api_connection({
        key: record[key] for key in (
            "name", "base_url", "model_ids", "default_model",
            "supports_tools", "supports_image", "enabled",
        ) if key in record
    } | {
        "supports_tools": record.get("supports_tools", False),
        "supports_image": record.get("supports_image", False),
    })
    if record["protocol"] != PROTOCOL:
        raise CustomAPIConnectionError("Saved custom API protocol is unsupported.")
    return {"id": record["id"], **clean}


def list_custom_api_connections():
    with LOCK:
        try:
            raw = CONFIG_PATH.read_bytes()
        except FileNotFoundError:
            return []
        except OSError:
            raise CustomAPIConnectionError(
                "Could not read custom API connections."
            ) from None
        if len(raw) > MAX_BYTES:
            raise CustomAPIConnectionError("Custom API connection settings are too large.")
        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise CustomAPIConnectionError(
                "Saved custom API connection settings are invalid."
            ) from None
        if (
            not isinstance(payload, dict)
            or set(payload) != {"version", "connections"}
            or type(payload["version"]) is not int
            or payload["version"] != 1
            or not isinstance(payload["connections"], list)
            or len(payload["connections"]) > MAX_CONNECTIONS
        ):
            raise CustomAPIConnectionError("Saved custom API connection settings are invalid.")

        records = [_validate_record(item) for item in payload["connections"]]
        identifiers = [item["id"] for item in records]
        if len(identifiers) != len(set(identifiers)):
            raise CustomAPIConnectionError("Saved custom API connection IDs are duplicated.")
        return records


def get_custom_api_connection(connection_id):
    return next(
        (item for item in list_custom_api_connections()
         if item["id"] == connection_id),
        None,
    )


def _write_connections(records):
    payload = {"version": 1, "connections": records}
    raw = json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")
    if len(raw) > MAX_BYTES:
        raise CustomAPIConnectionError("Custom API connection settings are too large.")

    temporary = None
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            dir=CONFIG_PATH.parent,
            prefix=".custom-api-connections-",
            delete=False,
        ) as stream:
            temporary = stream.name
            os.chmod(temporary, 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        # os.replace is the commit point: any earlier error leaves the
        # existing registry file untouched.
        os.replace(temporary, CONFIG_PATH)
    except OSError:
        raise CustomAPIConnectionPersistenceError(
            "Could not persist custom API connection settings."
        ) from None
    finally:
        if temporary and os.path.exists(temporary):
            try:
                os.unlink(temporary)
            except OSError:
                pass


def create_custom_api_connection(payload, *, connection_id=None):
    clean = validate_custom_api_connection(payload)
    connection_id = connection_id or new_connection_id()
    with custom_api_profile_mutation(connection_id):
        with LOCK:
            records = list_custom_api_connections()
            if len(records) >= MAX_CONNECTIONS:
                raise CustomAPIConnectionError("The maximum number of custom API connections has been reached.")
            if any(item["id"] == connection_id for item in records):
                raise CustomAPIConnectionError("That custom API connection already exists.")
            record = {"id": connection_id, **clean}
            records.append(record)
            _write_connections(records)
            PROFILE_GENERATIONS[connection_id] = PROFILE_GENERATIONS.get(connection_id, 0) + 1
            return record


def update_custom_api_connection(connection_id, payload):
    clean = validate_custom_api_connection(payload)
    with custom_api_profile_mutation(connection_id):
        with LOCK:
            records = list_custom_api_connections()
            for index, item in enumerate(records):
                if item["id"] == connection_id:
                    updated = {"id": connection_id, **clean}
                    records[index] = updated
                    _write_connections(records)
                    PROFILE_GENERATIONS[connection_id] = PROFILE_GENERATIONS.get(connection_id, 0) + 1
                    return item, updated
    raise CustomAPIConnectionError("Custom API connection not found.")


def delete_custom_api_connection(connection_id):
    with custom_api_profile_mutation(connection_id):
        with LOCK:
            records = list_custom_api_connections()
            updated = [item for item in records if item["id"] != connection_id]
            if len(updated) == len(records):
                return False
            _write_connections(updated)
            PROFILE_GENERATIONS[connection_id] = PROFILE_GENERATIONS.get(connection_id, 0) + 1
            return True


def public_custom_api_connection(record):
    return {
        key: record[key] for key in (
            "id", "name", "protocol", "base_url", "model_ids",
            "default_model", "supports_tools", "supports_image", "enabled",
        )
    }


def custom_api_model_records(record):
    return [
        {
            "id": model_id,
            "name": model_id,
            "context_length": 0,
            "capabilities": {
                "text": True,
                "tools": record["supports_tools"],
                "image": record["supports_image"],
                "document": False,
            },
            "source": "user-configured",
        }
        for model_id in record["model_ids"]
    ]

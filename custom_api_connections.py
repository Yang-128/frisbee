"""User-managed OpenAI-compatible API connections.

Credentials are deliberately stored through the existing provider credential
backends; this registry contains endpoint and model metadata only.
"""
import ipaddress
import json
import os
import re
import tempfile
import uuid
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

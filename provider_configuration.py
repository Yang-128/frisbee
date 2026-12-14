"""Secret-free, validated provider configuration storage."""

import hashlib
import json
import os
import tempfile
import uuid
from threading import RLock

from runtime import DATA_DIR
from preferences import load_preferences
from storage import connect, list_workflows, replace_workflows, set_user_preferences
from workflows import (
    WorkflowError,
    validate_workflow,
    workflow_revision,
)


CONFIG_PATH = DATA_DIR / "provider_configuration.json"
MAX_BYTES = 32768
MAX_APP_CONFIGURATION_BYTES = 5 * 1024 * 1024
LOCK = RLock()
MODES = {"auto", "enabled", "disabled", "removed"}
APP_CONFIGURATION_FORMAT = "my-ai-agent-configuration"
APP_CONFIGURATION_VERSION = 4


class ConfigurationError(ValueError):
    pass


class ConfigurationConflict(ConfigurationError):
    pass


def default_preference():
    return {"mode": "auto", "label": ""}


def validate_configuration(payload, known_providers):
    if (
        not isinstance(payload, dict)
        or set(payload) != {"version", "providers"}
        or type(payload["version"]) is not int
        or payload["version"] != 1
        or not isinstance(payload["providers"], dict)
    ):
        raise ConfigurationError("Invalid configuration format.")

    result = {}

    for provider, settings in payload["providers"].items():
        if provider not in known_providers:
            raise ConfigurationError("Unknown provider.")

        if (
            not isinstance(settings, dict)
            or set(settings) != {"mode", "label"}
        ):
            raise ConfigurationError(
                "Only mode and label may be imported."
            )

        mode = settings["mode"]
        label = settings["label"]

        if not isinstance(mode, str) or mode not in MODES:
            raise ConfigurationError("Invalid provider mode.")

        if (
            not isinstance(label, str)
            or len(label) > 80
            or (label and not label.isprintable())
        ):
            raise ConfigurationError("Invalid provider label.")

        result[provider] = {
            "mode": mode,
            "label": "" if mode == "removed" else label.strip(),
        }

    return {"version": 1, "providers": result}


def validate_app_configuration(
    payload, known_providers, tool_definitions=None
):
    try:
        serialized = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ConfigurationError("Invalid app configuration format.") from None

    if len(serialized) > MAX_APP_CONFIGURATION_BYTES:
        raise ConfigurationError("Configuration is too large.")

    sections = None
    if (
        isinstance(payload, dict)
        and set(payload) == {"version", "providers"}
        and type(payload["version"]) is int
        and payload["version"] == 1
    ):
        sections = {
            "providers": validate_configuration(payload, known_providers)
        }
    elif (
        isinstance(payload, dict)
        and set(payload) == {"format", "version", "sections"}
        and payload["format"] == APP_CONFIGURATION_FORMAT
        and type(payload["version"]) is int
        and payload["version"] == 2
        and isinstance(payload["sections"], dict)
        and set(payload["sections"]) == {"providers"}
    ):
        sections = {
            "providers": validate_configuration(
                payload["sections"]["providers"], known_providers
            )
        }
    elif (
        isinstance(payload, dict)
        and set(payload) == {"format", "version", "sections"}
        and payload["format"] == APP_CONFIGURATION_FORMAT
        and type(payload["version"]) is int
        and payload["version"] in {3, APP_CONFIGURATION_VERSION}
        and isinstance(payload["sections"], dict)
        and set(payload["sections"]) == {
            "providers", "preferences", "workflows"
        }
    ):
        providers = validate_configuration(
            payload["sections"]["providers"], known_providers
        )
        from preferences import validate_preferences

        preferences = validate_preferences(
            payload["sections"]["preferences"]
        )
        workflows = validate_portable_workflows(
            payload["sections"]["workflows"],
            tool_definitions or [],
        )
        sections = {
            "providers": providers,
            "preferences": preferences,
            "workflows": workflows,
        }
    else:
        raise ConfigurationError("Invalid app configuration format.")

    return {
        "format": APP_CONFIGURATION_FORMAT,
        "version": APP_CONFIGURATION_VERSION,
        "sections": sections,
    }


def validate_portable_workflows(payload, tool_definitions):
    if not isinstance(payload, list) or len(payload) > 100:
        raise ConfigurationError("Invalid workflows section.")

    result = []
    seen = set()
    try:
        for item in payload:
            if (
                not isinstance(item, dict)
                or set(item) != {"id", "definition"}
                or not isinstance(item["id"], str)
                or item["id"] in seen
            ):
                raise WorkflowError("Invalid workflow export entry.")
            if str(uuid.UUID(item["id"])) != item["id"]:
                raise WorkflowError("Invalid workflow export ID.")
            seen.add(item["id"])
            definition = validate_workflow(
                item["definition"], tool_definitions
            )
            result.append({
                "id": item["id"],
                "definition": definition,
            })
    except WorkflowError as error:
        raise ConfigurationError(str(error)) from None
    except (TypeError, ValueError, KeyError) as error:
        raise ConfigurationError(
            "Workflow export contains invalid data."
        ) from error
    return result


def export_app_configuration(known_providers, tool_definitions, db=None):
    preferences = load_preferences(db)
    workflows = [
        {"id": item["id"], "definition": item["definition"]}
        for item in list_workflows(db)
    ]
    workflows = validate_portable_workflows(workflows, tool_definitions)
    return {
        "format": APP_CONFIGURATION_FORMAT,
        "version": APP_CONFIGURATION_VERSION,
        "sections": {
            "providers": load_configuration(known_providers),
            "preferences": {
                "version": preferences["version"],
                "preferences": preferences["preferences"],
            },
            "workflows": workflows,
        },
    }


def preview_app_configuration(
    payload, known_providers, tool_definitions
):
    clean = validate_app_configuration(
        payload, known_providers, tool_definitions
    )
    current_configuration = export_app_configuration(
        known_providers, tool_definitions
    )
    current_sections = current_configuration["sections"]
    current = current_sections["providers"]["providers"]
    imported = clean["sections"]["providers"]["providers"]
    changes = []

    for provider in sorted(current.keys() | imported.keys()):
        before = current.get(provider, default_preference())
        after = imported.get(provider, default_preference())
        changed = {
            key: {"from": before[key], "to": after[key]}
            for key in ("mode", "label")
            if before[key] != after[key]
        }
        if changed:
            changes.append({
                "provider": provider,
                "changes": changed,
            })

    section_changes = {
        "providers": {"strategy": "replace", "changes": changes},
    }
    if "preferences" in clean["sections"]:
        before = current_sections["preferences"]["preferences"]
        after = clean["sections"]["preferences"]["preferences"]
        section_changes["preferences"] = {
            "strategy": "replace",
            "changes": {
                key: {"from": before.get(key), "to": value}
                for key, value in after.items()
                if before.get(key) != value
            },
        }
    if "workflows" in clean["sections"]:
        before = {
            item["id"]: item["definition"]
            for item in current_sections["workflows"]
        }
        after = {
            item["id"]: item["definition"]
            for item in clean["sections"]["workflows"]
        }
        section_changes["workflows"] = {
            "strategy": "replace",
            "added": [
                {"id": item_id, "name": after[item_id]["name"]}
                for item_id in sorted(after.keys() - before.keys())
            ],
            "updated": [
                {"id": item_id, "name": after[item_id]["name"]}
                for item_id in sorted(after.keys() & before.keys())
                if after[item_id] != before[item_id]
            ],
            "removed": [
                {"id": item_id, "name": before[item_id]["name"]}
                for item_id in sorted(before.keys() - after.keys())
            ],
        }

    return {
        "format": APP_CONFIGURATION_FORMAT,
        "version": APP_CONFIGURATION_VERSION,
        "base_revision": configuration_revision(current_configuration),
        "sections": section_changes,
    }


def configuration_revision(configuration):
    serialized = json.dumps(
        configuration, sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _restore_configuration_file(raw):
    if raw is None:
        CONFIG_PATH.unlink(missing_ok=True)
        return

    temp = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=CONFIG_PATH.parent,
            prefix=".provider-config-restore-",
            delete=False,
        ) as stream:
            temp = stream.name
            os.chmod(temp, 0o600)
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, CONFIG_PATH)
    except OSError:
        if temp:
            try:
                os.unlink(temp)
            except OSError:
                pass
        raise ConfigurationError(
            "Configuration import failed and the previous "
            "provider settings could not be restored."
        ) from None


def apply_app_configuration(
    payload, known_providers, tool_definitions, expected_revision
):
    clean = validate_app_configuration(
        payload, known_providers, tool_definitions
    )
    with LOCK:
        with connect() as db:
            db.execute("BEGIN IMMEDIATE")
            current = export_app_configuration(
                known_providers, tool_definitions, db
            )
            if configuration_revision(current) != expected_revision:
                raise ConfigurationConflict(
                    "Settings changed after preview. Preview the import again."
                )

            old_file = (
                CONFIG_PATH.read_bytes()
                if CONFIG_PATH.exists()
                else None
            )
            provider_file_changed = False
            try:
                sections = clean["sections"]
                if "preferences" in sections:
                    set_user_preferences(sections["preferences"], db)
                if "workflows" in sections:
                    replace_workflows(
                        [
                            {
                                **item,
                                "revision": workflow_revision(
                                    item["definition"]
                                ),
                            }
                            for item in sections["workflows"]
                        ],
                        db,
                    )
                if "providers" in sections:
                    save_configuration(
                        sections["providers"], known_providers
                    )
                    provider_file_changed = True
                db.commit()
            except Exception:
                db.rollback()
                if provider_file_changed:
                    _restore_configuration_file(old_file)
                raise
        return export_app_configuration(known_providers, tool_definitions)


def load_configuration(known_providers):
    with LOCK:
        try:
            with CONFIG_PATH.open("rb") as stream:
                raw = stream.read(MAX_BYTES + 1)
        except FileNotFoundError:
            return {"version": 1, "providers": {}}
        except OSError:
            raise ConfigurationError(
                "Could not read provider configuration."
            ) from None

        if len(raw) > MAX_BYTES:
            raise ConfigurationError("Configuration is too large.")

        try:
            payload = json.loads(raw)
        except (ValueError, UnicodeError):
            raise ConfigurationError(
                "Saved provider configuration is invalid."
            ) from None

        return validate_configuration(payload, known_providers)


def save_configuration(payload, known_providers):
    clean = validate_configuration(payload, known_providers)
    raw = json.dumps(clean, indent=2, ensure_ascii=False).encode()

    if len(raw) > MAX_BYTES:
        raise ConfigurationError("Configuration is too large.")

    with LOCK:
        temp = None

        try:
            with tempfile.NamedTemporaryFile(
                dir=CONFIG_PATH.parent,
                prefix=".provider-config-",
                delete=False,
            ) as stream:
                temp = stream.name
                os.chmod(temp, 0o600)
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())

            os.replace(temp, CONFIG_PATH)
        except OSError:
            raise ConfigurationError(
                "Could not save provider configuration."
            ) from None
        finally:
            if temp and os.path.exists(temp):
                os.unlink(temp)

    return clean


def preference(provider, known_providers):
    return load_configuration(
        known_providers
    )["providers"].get(provider, default_preference())


def is_enabled(provider, known_providers):
    return preference(
        provider, known_providers
    )["mode"] in {"auto", "enabled"}

"""Validated, persistent user preferences."""

import hashlib
import json
import re

from storage import connect, get_user_preferences, set_user_preferences


PREFERENCES_VERSION = 2
DEFAULT_PREFERENCES = {
    "response_verbosity": "balanced",
    "reasoning_effort_by_model": {},
}
RESPONSE_VERBOSITIES = {"concise", "balanced", "detailed"}
REASONING_PREFERENCE_VALUES = {
    "auto", "none", "minimal", "low", "medium", "high", "xhigh", "max",
}
MODEL_PREFERENCE_KEY = re.compile(r"^[a-z0-9_-]{1,40}:.{1,256}$", re.I)


class PreferencesError(ValueError):
    pass


class PreferencesConflict(PreferencesError):
    pass


def validate_preferences(payload):
    if (
        not isinstance(payload, dict)
        or set(payload) != {"version", "preferences"}
        or type(payload["version"]) is not int
        or not isinstance(payload["preferences"], dict)
    ):
        raise PreferencesError("Invalid preferences format.")

    version = payload["version"]
    values = payload["preferences"]

    # Migrate the existing v1 shape without discarding response detail.
    if version == 1 and set(values) == {"response_verbosity"}:
        values = {
            "response_verbosity": values["response_verbosity"],
            "reasoning_effort_by_model": {},
        }
    elif version != PREFERENCES_VERSION or set(values) != set(DEFAULT_PREFERENCES):
        raise PreferencesError("Invalid preferences format.")

    verbosity = values["response_verbosity"]
    if not isinstance(verbosity, str) or verbosity not in RESPONSE_VERBOSITIES:
        raise PreferencesError("Invalid response verbosity.")

    reasoning_preferences = values["reasoning_effort_by_model"]
    if (
        not isinstance(reasoning_preferences, dict)
        or len(reasoning_preferences) > 200
    ):
        raise PreferencesError("Invalid model reasoning preferences.")

    normalized_reasoning = {}
    for key, effort in reasoning_preferences.items():
        if (
            not isinstance(key, str)
            or not MODEL_PREFERENCE_KEY.fullmatch(key)
            or not isinstance(effort, str)
            or effort not in REASONING_PREFERENCE_VALUES
        ):
            raise PreferencesError("Invalid model reasoning preference.")
        provider, model = key.split(":", 1)
        if not model.strip() or any(ord(char) < 32 for char in model):
            raise PreferencesError("Invalid model reasoning preference.")
        normalized_reasoning[key] = effort

    return {
        "version": PREFERENCES_VERSION,
        "preferences": {
            "response_verbosity": verbosity,
            "reasoning_effort_by_model": normalized_reasoning,
        },
    }


def _revision(configuration):
    serialized = json.dumps(
        configuration, sort_keys=True, ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(serialized).hexdigest()


def _default_configuration():
    return {
        "version": PREFERENCES_VERSION,
        "preferences": {
            "response_verbosity": DEFAULT_PREFERENCES["response_verbosity"],
            "reasoning_effort_by_model": {},
        },
    }


def load_preferences(db=None):
    stored = get_user_preferences(db)
    configuration = (
        _default_configuration()
        if stored is None
        else validate_preferences(stored)
    )
    return {**configuration, "revision": _revision(configuration)}


def save_preferences(payload, expected_revision):
    clean = validate_preferences(payload)
    if not isinstance(expected_revision, str):
        raise PreferencesConflict(
            "Reload preferences before saving."
        )

    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        stored = get_user_preferences(db)
        current = (
            _default_configuration()
            if stored is None
            else validate_preferences(stored)
        )
        if expected_revision != _revision(current):
            raise PreferencesConflict(
                "Preferences changed after they were loaded. Reload before saving."
            )
        set_user_preferences(clean, db)
    return load_preferences()


def reset_preferences(expected_revision):
    return save_preferences(
        _default_configuration(),
        expected_revision,
    )

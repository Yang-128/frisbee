import json
import os
import sqlite3
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException
from starlette.datastructures import URL

import provider_configuration as config
import app

from providers import (
    PROVIDERS,
    provider_enabled,
    get_provider_client,
    get_provider_model,
    get_available_models,
    SESSION_PROVIDER_KEYS,
)

from app import (
    export_app_configuration_endpoint,
    import_app_configuration_endpoint,
    export_provider_configuration,
    import_provider_configuration,
    preview_app_configuration_endpoint,
)
import preferences
import storage
from workflows import validate_workflow, workflow_revision


class ProviderConfigurationTests(unittest.TestCase):

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)

        self.path = Path(directory.name) / "providers.json"
        patcher = patch.object(
            storage, "DB_PATH", Path(directory.name) / "agent.sqlite"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.init_db()

        self.tool_definitions = [{
            "type": "function",
            "function": {
                "name": "app_summarize_text",
                "description": "Summarize text.",
                "parameters": {
                    "type": "object",
                    "properties": {"text": {"type": "string"}},
                    "required": ["text"],
                    "additionalProperties": False,
                },
            },
        }]
        patcher = patch.object(
            app, "get_all_tool_definitions",
            return_value=self.tool_definitions,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        patcher = patch.object(
            config, "CONFIG_PATH", self.path
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        patcher = patch.dict(
            SESSION_PROVIDER_KEYS, {}, clear=True
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        self.request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            url=URL("http://127.0.0.1:8000"),
            headers={"origin": "http://127.0.0.1:8000"},
        )

    def payload(self, mode="enabled", label="My Groq"):
        return {
            "version": 1,
            "providers": {
                "groq": {"mode": mode, "label": label}
            },
        }

    def save(self, mode="enabled", label="My Groq"):
        return config.save_configuration(
            self.payload(mode, label), PROVIDERS
        )

    def import_app_configuration(self, payload):
        preview = preview_app_configuration_endpoint(
            self.request, payload
        )
        self.request.headers["if-match"] = preview["base_revision"]
        try:
            return import_app_configuration_endpoint(
                self.request, payload
            )
        finally:
            self.request.headers.pop("if-match", None)

    def test_default_configuration(self):
        self.assertEqual(
            config.load_configuration(PROVIDERS),
            {"version": 1, "providers": {}},
        )
        self.assertTrue(provider_enabled("groq"))

    def test_configuration_persists(self):
        self.save("enabled", "My preferred provider")

        self.assertTrue(self.path.exists())
        self.assertEqual(
            config.load_configuration(PROVIDERS),
            self.payload("enabled", "My preferred provider"),
        )

    def test_configuration_file_permissions(self):
        self.save()

        self.assertEqual(
            os.stat(self.path).st_mode & 0o777, 0o600
        )

    def test_default_model_falls_back_only_to_a_published_free_model(self):
        free_models = [{
            "id": "groq/free-model",
            "name": "Free Model",
            "free": True,
            "capabilities": {"tools": True},
            "context_length": 131072,
        }]
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.discover_free_models", return_value=free_models),
        ):
            self.assertEqual(get_provider_model("groq"), "groq/free-model")

    def test_default_model_prefers_configured_model_when_it_is_in_free_listing(self):
        free_models = [{
            "id": PROVIDERS["groq"]["default_model"],
            "name": "Configured free default",
            "free": True,
        }]
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.discover_free_models", return_value=free_models),
        ):
            self.assertEqual(
                get_provider_model("groq"),
                PROVIDERS["groq"]["default_model"],
            )

    def test_default_model_fails_closed_when_no_free_model_is_listed(self):
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.discover_free_models", return_value=[]),
        ):
            with self.assertRaisesRegex(ValueError, "zero-cost Free Tier"):
                get_provider_model("groq")

    def test_provider_status_never_returns_a_paid_configured_default(self):
        free_models = [{
            "id": "groq/free-model",
            "name": "Free Model",
            "free": True,
            "capabilities": {"tools": True},
            "context_length": 131072,
        }]
        with (
            patch.object(app, "provider_picker_models",
                         side_effect=lambda provider: free_models if provider == "groq" else []),
            patch.object(app, "provider_enabled", return_value=True),
            patch.object(app, "provider_preference", return_value={}),
            patch.object(app, "credential_status", return_value={"configured": True}),
        ):
            providers = {item["id"]: item for item in app.provider_status()}
        groq = providers["groq"]
        self.assertEqual(groq["default_model"], "groq/free-model")
        self.assertEqual(groq["display_model"], "Free Model")
        self.assertEqual([m["id"] for m in groq["models"]], ["groq/free-model"])
        self.assertEqual(providers["openrouter"]["default_model"], "")
        self.assertEqual(providers["openrouter"]["display_model"], "No free model available")

    @patch("providers.provider_key")
    def test_disabled_provider_blocks_client(self, key):
        self.save("disabled")

        with self.assertRaises(ValueError):
            get_provider_client("groq")

        key.assert_not_called()

    def test_disabled_provider_blocks_model(self):
        self.save("disabled")

        with self.assertRaises(ValueError):
            get_provider_model("groq")

    @patch("providers.provider_key")
    def test_disabled_provider_blocks_model_discovery(self, key):
        self.save("disabled")

        self.assertEqual(
            get_available_models("groq"), []
        )

        key.assert_not_called()

    def test_removed_provider_is_disabled(self):
        self.save("removed")

        self.assertFalse(provider_enabled("groq"))
        self.assertEqual(
            config.preference("groq", PROVIDERS)["label"],
            "",
        )

    def test_removed_provider_can_be_restored(self):
        self.save("removed")
        self.save("enabled")

        self.assertTrue(provider_enabled("groq"))

    def test_unknown_provider_rejected(self):
        payload = self.payload()
        payload["providers"]["unknown"] = {
            "mode": "enabled",
            "label": "",
        }

        with self.assertRaises(config.ConfigurationError):
            config.save_configuration(payload, PROVIDERS)

        self.assertFalse(self.path.exists())

    def test_invalid_modes_rejected(self):
        for mode in ("invalid", True, [], None):
            with self.subTest(mode=mode):
                with self.assertRaises(config.ConfigurationError):
                    self.save(mode)

    def test_invalid_labels_rejected(self):
        for label in ("x" * 81, "bad\nlabel", None):
            with self.subTest(label=label):
                with self.assertRaises(config.ConfigurationError):
                    self.save(label=label)

    def test_api_key_field_rejected(self):
        payload = self.payload()
        payload["providers"]["groq"]["api_key"] = "secret"

        with self.assertRaises(config.ConfigurationError):
            config.save_configuration(payload, PROVIDERS)

    def test_endpoint_override_rejected(self):
        payload = self.payload()
        payload["providers"]["groq"]["base_url"] = (
            "https://example.com"
        )

        with self.assertRaises(config.ConfigurationError):
            config.save_configuration(payload, PROVIDERS)

    def test_invalid_import_preserves_previous_configuration(self):
        self.save()
        previous = self.path.read_bytes()

        with self.assertRaises(config.ConfigurationError):
            config.save_configuration(
                {"version": 999, "providers": {}},
                PROVIDERS,
            )

        self.assertEqual(self.path.read_bytes(), previous)

    def test_app_configuration_import_rejects_stale_preview(self):
        payload = {
            "format": "my-ai-agent-configuration",
            "version": 2,
            "sections": {"providers": self.payload("disabled")},
        }
        preview = preview_app_configuration_endpoint(
            self.request, payload
        )
        self.save("enabled", "Changed after preview")
        self.request.headers["if-match"] = preview["base_revision"]

        with self.assertRaises(HTTPException) as ctx:
            import_app_configuration_endpoint(self.request, payload)

        self.assertEqual(ctx.exception.status_code, 409)
        self.assertEqual(
            config.load_configuration(PROVIDERS),
            self.payload("enabled", "Changed after preview"),
        )

    def test_corrupted_configuration_does_not_enable_provider(self):
        self.path.write_text("invalid JSON")

        with self.assertRaises(config.ConfigurationError):
            provider_enabled("groq")

    def test_configuration_size_limit(self):
        self.path.write_bytes(
            b"x" * (config.MAX_BYTES + 1)
        )

        with self.assertRaises(config.ConfigurationError):
            config.load_configuration(PROVIDERS)

    def test_export_does_not_include_stored_credentials(self):
        SESSION_PROVIDER_KEYS["groq"] = "test-secret-key"
        self.save()

        exported = json.dumps(
            export_provider_configuration()
        )

        self.assertNotIn("test-secret-key", exported)
        self.assertNotIn("api_key", exported)
        self.assertNotIn("base_url", exported)

    def test_app_configuration_export_does_not_include_credentials(self):
        SESSION_PROVIDER_KEYS["groq"] = "test-secret-key"
        self.save()

        exported = json.dumps(export_app_configuration_endpoint())

        self.assertNotIn("test-secret-key", exported)
        self.assertNotIn("api_key", exported)
        self.assertNotIn("base_url", exported)

    def test_import_preserves_credentials(self):
        SESSION_PROVIDER_KEYS["groq"] = "existing-key"

        import_provider_configuration(
            self.request, self.payload("removed")
        )

        self.assertEqual(
            SESSION_PROVIDER_KEYS["groq"], "existing-key"
        )

    def test_remote_import_rejected(self):
        self.request.client.host = "192.168.1.100"

        with self.assertRaises(HTTPException) as ctx:
            import_provider_configuration(
                self.request, self.payload()
            )

        self.assertEqual(ctx.exception.status_code, 403)
        self.assertFalse(self.path.exists())

    def test_cross_origin_import_rejected(self):
        self.request.headers["origin"] = "https://example.com"

        with self.assertRaises(HTTPException) as ctx:
            import_provider_configuration(
                self.request, self.payload()
            )

        self.assertEqual(ctx.exception.status_code, 403)
        self.assertFalse(self.path.exists())

    def test_import_export_roundtrip(self):
        payload = self.payload()

        import_provider_configuration(self.request, payload)

        self.assertEqual(
            export_provider_configuration(), payload
        )

    def test_versioned_app_configuration_roundtrip(self):
        self.save()
        current_preferences = preferences.load_preferences()
        preferences.save_preferences(
            {
                "version": 1,
                "preferences": {"response_verbosity": "detailed"},
            },
            current_preferences["revision"],
        )
        definition = validate_workflow(
            {
                "version": 1,
                "name": "Summarize",
                "description": "",
                "parameters": [],
                "steps": [{
                    "id": "summary",
                    "capability_id": "writing.summarize_text",
                    "instruction": "Summarize the source.",
                    "depends_on": [],
                    "inputs": {"text": "source text"},
                    "mappings": {},
                }],
            },
            self.tool_definitions,
        )
        storage.save_workflow(
            "c9a5d752-fd93-4bdb-b9cd-f64e2d245810",
            definition,
            workflow_revision(definition),
        )

        exported = export_app_configuration_endpoint()

        self.assertEqual(exported["format"], "my-ai-agent-configuration")
        self.assertEqual(exported["version"], 3)
        self.assertEqual(
            exported["sections"]["providers"], self.payload()
        )
        self.assertEqual(
            exported["sections"]["preferences"]["preferences"][
                "response_verbosity"
            ],
            "detailed",
        )
        self.assertEqual(
            exported["sections"]["workflows"][0]["definition"]["name"],
            "Summarize",
        )
        preview_payload = json.loads(json.dumps(exported))
        preview_payload["sections"]["preferences"]["preferences"][
            "response_verbosity"
        ] = "concise"
        preview_payload["sections"]["workflows"] = []
        preview = preview_app_configuration_endpoint(
            self.request, preview_payload
        )
        self.assertEqual(
            preview["sections"]["preferences"]["changes"][
                "response_verbosity"
            ],
            {"from": "detailed", "to": "concise"},
        )
        self.assertEqual(
            preview["sections"]["workflows"]["removed"][0]["name"],
            "Summarize",
        )

        self.import_app_configuration(
            {
                "format": exported["format"],
                "version": exported["version"],
                "sections": {
                    **exported["sections"],
                    "providers": self.payload("disabled"),
                },
            }
        )
        self.assertEqual(
            config.load_configuration(PROVIDERS),
            self.payload("disabled"),
        )
        self.assertEqual(
            preferences.load_preferences()["preferences"][
                "response_verbosity"
            ],
            "detailed",
        )
        self.assertEqual(len(storage.list_workflows()), 1)

    def test_app_configuration_preview_shows_changes_without_writing(self):
        self.save()
        previous = self.path.read_bytes()

        preview = preview_app_configuration_endpoint(
            self.request,
            {
                "format": "my-ai-agent-configuration",
                "version": 2,
                "sections": {"providers": self.payload("disabled", "New label")},
            },
        )

        self.assertEqual(
            preview["sections"]["providers"]["strategy"], "replace"
        )
        self.assertEqual(
            preview["sections"]["providers"]["changes"],
            [{
                "provider": "groq",
                "changes": {
                    "mode": {"from": "enabled", "to": "disabled"},
                    "label": {"from": "My Groq", "to": "New label"},
                },
            }],
        )
        self.assertEqual(self.path.read_bytes(), previous)

    def test_app_bundle_accepts_provider_only_v1(self):
        self.import_app_configuration(self.payload())

        self.assertEqual(
            export_provider_configuration(), self.payload()
        )

    def test_app_bundle_rejects_unknown_sections_and_secret_fields(self):
        valid = {
            "format": "my-ai-agent-configuration",
            "version": 2,
            "sections": {"providers": self.payload()},
        }
        invalid_payloads = []
        unknown_section = json.loads(json.dumps(valid))
        unknown_section["sections"]["credentials"] = {}
        invalid_payloads.append(unknown_section)

        secret_field = json.loads(json.dumps(valid))
        secret_field["sections"]["providers"]["providers"]["groq"][
            "api_key"
        ] = "secret"
        invalid_payloads.append(secret_field)

        for payload in invalid_payloads:
            with self.subTest(payload=payload):
                with self.assertRaises(HTTPException) as ctx:
                    import_app_configuration_endpoint(self.request, payload)
                self.assertEqual(ctx.exception.status_code, 422)
                self.assertFalse(self.path.exists())

    def test_failed_app_bundle_write_preserves_previous_configuration(self):
        self.save()
        previous = self.path.read_bytes()

        with patch.object(config.os, "replace", side_effect=OSError):
            with self.assertRaises(HTTPException) as ctx:
                self.import_app_configuration(
                    {
                        "format": "my-ai-agent-configuration",
                        "version": 2,
                        "sections": {
                            "providers": self.payload("disabled")
                        },
                    },
                )

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(self.path.read_bytes(), previous)

    def test_failed_v3_write_preserves_all_sections_and_credentials(self):
        self.save("enabled", "Existing")
        current_preferences = preferences.load_preferences()
        preferences.save_preferences(
            {
                "version": 1,
                "preferences": {"response_verbosity": "concise"},
            },
            current_preferences["revision"],
        )
        definition = validate_workflow(
            {
                "version": 1,
                "name": "Existing workflow",
                "description": "",
                "parameters": [],
                "steps": [{
                    "id": "summary",
                    "capability_id": "writing.summarize_text",
                    "instruction": "Summarize the source.",
                    "depends_on": [],
                    "inputs": {"text": "source text"},
                    "mappings": {},
                }],
            },
            self.tool_definitions,
        )
        workflow_id = "c9a5d752-fd93-4bdb-b9cd-f64e2d245810"
        storage.save_workflow(
            workflow_id, definition, workflow_revision(definition)
        )
        SESSION_PROVIDER_KEYS["groq"] = "existing-secret"
        previous_file = self.path.read_bytes()

        payload = {
            "format": "my-ai-agent-configuration",
            "version": 3,
            "sections": {
                "providers": self.payload("disabled", "Imported"),
                "preferences": {
                    "version": 1,
                    "preferences": {"response_verbosity": "detailed"},
                },
                "workflows": [],
            },
        }
        with patch.object(config.os, "replace", side_effect=OSError):
            with self.assertRaises(HTTPException) as ctx:
                self.import_app_configuration(payload)

        self.assertEqual(ctx.exception.status_code, 422)
        self.assertEqual(self.path.read_bytes(), previous_file)
        self.assertEqual(
            preferences.load_preferences()["preferences"][
                "response_verbosity"
            ],
            "concise",
        )
        self.assertEqual(
            [item["definition"]["name"] for item in storage.list_workflows()],
            ["Existing workflow"],
        )
        self.assertEqual(
            SESSION_PROVIDER_KEYS["groq"], "existing-secret"
        )

    def test_database_commit_failure_atomically_restores_provider_file(self):
        self.save("enabled", "Existing")
        previous_file = self.path.read_bytes()
        payload = {
            "format": "my-ai-agent-configuration",
            "version": 3,
            "sections": {
                "providers": self.payload("disabled", "Imported"),
                "preferences": {
                    "version": 1,
                    "preferences": {"response_verbosity": "detailed"},
                },
                "workflows": [],
            },
        }
        preview = config.preview_app_configuration(
            payload, PROVIDERS, self.tool_definitions
        )
        original_connect = config.connect

        class FailingCommitConnection:
            def __init__(self):
                self.connection = original_connect()

            def __enter__(self):
                self.connection.__enter__()
                return self

            def __exit__(self, error_type, error, traceback):
                return self.connection.__exit__(
                    error_type, error, traceback
                )

            def commit(self):
                raise sqlite3.OperationalError("simulated commit failure")

            def __getattr__(self, name):
                return getattr(self.connection, name)

        with patch.object(
            config,
            "connect",
            side_effect=FailingCommitConnection,
        ):
            with self.assertRaises(sqlite3.OperationalError):
                config.apply_app_configuration(
                    payload,
                    PROVIDERS,
                    self.tool_definitions,
                    preview["base_revision"],
                )

        self.assertEqual(self.path.read_bytes(), previous_file)
        self.assertEqual(
            config.load_configuration(PROVIDERS),
            self.payload("enabled", "Existing"),
        )
        self.assertEqual(
            preferences.load_preferences()["preferences"][
                "response_verbosity"
            ],
            "balanced",
        )


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import unittest

from pathlib import Path
from unittest.mock import patch

import httpx
import custom_api_connections as custom
import provider_credentials
import providers


class CustomAPIConnectionTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(
            custom, "CONFIG_PATH", Path(self.directory.name) / "custom.json"
        )
        patcher.start()
        self.addCleanup(patcher.stop)

        for mapping in (providers.SESSION_PROVIDER_KEYS,
                        providers.SESSION_PROVIDER_VALIDATION):
            patcher = patch.dict(mapping, {}, clear=True)
            patcher.start()
            self.addCleanup(patcher.stop)

        patcher = patch("providers.read_saved_credential", return_value=None)
        patcher.start()
        self.addCleanup(patcher.stop)

    def payload(self, **overrides):
        value = {
            "name": "Private Gateway",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["vendor/model-a", "model-b"],
            "default_model": "vendor/model-a",
            "supports_tools": True,
            "supports_image": False,
            "enabled": True,
        }
        value.update(overrides)
        return value

    def test_create_roundtrip_and_private_file_permissions(self):
        record = custom.create_custom_api_connection(self.payload())
        self.assertTrue(record["id"].startswith("custom-"))
        self.assertEqual(record["protocol"], custom.PROTOCOL)
        self.assertEqual(custom.get_custom_api_connection(record["id"]), record)
        self.assertEqual(
            os.stat(custom.CONFIG_PATH).st_mode & 0o777, 0o600
        )
        self.assertEqual(
            [item["id"] for item in custom.list_custom_api_connections()],
            [record["id"]],
        )

    def test_update_and_delete(self):
        record = custom.create_custom_api_connection(self.payload())
        previous, updated = custom.update_custom_api_connection(
            record["id"],
            self.payload(name="Updated Gateway", enabled=False),
        )
        self.assertEqual(previous["name"], "Private Gateway")
        self.assertEqual(updated["name"], "Updated Gateway")
        self.assertFalse(updated["enabled"])
        self.assertTrue(custom.delete_custom_api_connection(record["id"]))
        self.assertFalse(custom.delete_custom_api_connection(record["id"]))
        self.assertEqual(custom.list_custom_api_connections(), [])

    def test_default_model_uses_first_configured_model(self):
        clean = custom.validate_custom_api_connection(
            self.payload(default_model="")
        )
        self.assertEqual(clean["default_model"], "vendor/model-a")

    def test_rejects_invalid_model_ids_and_defaults(self):
        for model_ids in ([], ["good", "good"], [" bad"], ["bad model"], [1]):
            with self.subTest(model_ids=model_ids):
                with self.assertRaises(custom.CustomAPIConnectionError):
                    custom.validate_custom_api_connection(
                        self.payload(model_ids=model_ids)
                    )
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(
                self.payload(default_model="not-configured")
            )

    def test_rejects_unexpected_configuration_fields(self):
        value = self.payload(api_key="must-not-be-stored")
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(value)

    def test_rejects_non_boolean_capabilities(self):
        with self.assertRaises(custom.CustomAPIConnectionError):
            custom.validate_custom_api_connection(
                self.payload(supports_tools="yes")
            )

    def test_accepts_public_https_endpoint_and_normalizes_trailing_slash(self):
        self.assertEqual(
            custom.validate_base_url("https://api.example.com/v1/"),
            "https://api.example.com/v1",
        )

    def test_rejects_unsafe_or_ambiguous_endpoints(self):
        endpoints = (
            "http://api.example.com/v1",
            "https://user:pass@api.example.com/v1",
            "https://api.example.com/v1?token=secret",
            "https://api.example.com/v1#fragment",
            "https://localhost/v1",
            "https://service.local/v1",
            "https://api.example.test/v1",
            "https://127.0.0.1/v1",
            "https://192.168.1.10/v1",
            "https://169.254.169.254/latest",
            "https://api.example.com/v1/../admin",
        )
        for endpoint in endpoints:
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(custom.CustomAPIConnectionError):
                    custom.validate_base_url(endpoint)

    def test_custom_provider_is_available_through_normal_provider_contract(self):
        record = custom.create_custom_api_connection(self.payload())
        custom_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[custom_id] = "test-api-key"
        providers.SESSION_PROVIDER_VALIDATION[custom_id] = "verified"

        config = providers.provider_config(custom_id)
        self.assertEqual(config["name"], "Private Gateway")
        self.assertTrue(config["custom_api"])
        self.assertTrue(providers.provider_enabled(custom_id))
        self.assertEqual(providers.get_provider_model(custom_id), "vendor/model-a")

        models = providers.get_available_models(custom_id)
        self.assertEqual(
            [item["id"] for item in models],
            ["vendor/model-a", "model-b"],
        )
        self.assertEqual(models[0]["capabilities"]["tools"], True)
        self.assertEqual(models[0]["capabilities"]["image"], False)
        self.assertEqual(models[0]["source"], "user-configured")

    def test_disabled_custom_provider_cannot_dispatch_or_discover(self):
        record = custom.create_custom_api_connection(
            self.payload(enabled=False)
        )
        custom_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[custom_id] = "test-api-key"

        self.assertFalse(providers.provider_enabled(custom_id))
        self.assertEqual(providers.get_available_models(custom_id), [])
        with self.assertRaises(ValueError):
            providers.get_provider_client(custom_id)
        with self.assertRaises(ValueError):
            providers.get_provider_model(custom_id)

    def test_unconfigured_custom_provider_never_reads_an_environment_key(self):
        record = custom.create_custom_api_connection(self.payload())
        custom_id = record["id"]
        with patch.dict(os.environ, {"CUSTOM_API_KEY": "unrelated-secret"}):
            self.assertEqual(providers.provider_key(custom_id), "")
            status = providers.credential_status(custom_id)
        self.assertFalse(status["configured"])
        self.assertNotIn("unrelated-secret", str(status))

    def test_modelscope_is_first_class_and_discovers_account_models(self):
        config = providers.provider_config("modelscope")
        self.assertEqual(config["base_url"], "https://api-inference.modelscope.cn/v1")
        self.assertEqual(config["api_key"], "MODELSCOPE_API_KEY")
        self.assertEqual(config["default_model"], "Qwen/Qwen4-35B-A3B")
        self.assertEqual(config["catalog_type"], "available")
        self.assertTrue(config["show_in_provider_manager"])

        from types import SimpleNamespace
        page = SimpleNamespace(data=[
            SimpleNamespace(id="Qwen/Qwen4-35B-A3B"),
            SimpleNamespace(id="Qwen/bge-embedding-v1"),
        ])
        client = SimpleNamespace(models=SimpleNamespace(list=lambda: page))
        with patch.object(providers, "provider_enabled", return_value=True), patch.object(
            providers, "provider_key", return_value="modelscope-test-token"
        ), patch.object(providers, "get_provider_client", return_value=client):
            models = providers.get_available_models("modelscope", strict=True)
            discovered = providers.discover_free_models("modelscope")
        self.assertEqual([item["id"] for item in models], ["Qwen/Qwen4-35B-A3B"])
        self.assertTrue(models[0]["capabilities"]["image"])
        self.assertFalse(any(item.get("free_tier") for item in discovered))


class CustomAPICredentialValidationTests(unittest.TestCase):
    @patch("provider_credentials.httpx.get")
    def test_custom_endpoint_uses_models_route_bearer_auth_and_no_redirects(self, get):
        get.return_value = httpx.Response(
            200, json={"data": [{"id": "model-a"}]}
        )
        state = provider_credentials.validate_provider_key(
            "custom-test",
            "secret-test-key",
            custom_endpoint="https://api.example.com/v1",
        )
        self.assertEqual(state, "verified")
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://api.example.com/v1/models")
        self.assertEqual(
            kwargs["headers"]["Authorization"], "Bearer secret-test-key"
        )
        self.assertFalse(kwargs["follow_redirects"])
        self.assertFalse(kwargs["trust_env"])
        self.assertNotIn("secret-test-key", str(state))

    @patch("provider_credentials.httpx.get")
    def test_custom_endpoint_rejects_authentication_failure(self, get):
        get.return_value = httpx.Response(401, json={"error": "denied"})
        with self.assertRaises(provider_credentials.CredentialValidationError):
            provider_credentials.validate_provider_key(
                "custom-test", "secret-test-key",
                custom_endpoint="https://api.example.com/v1",
            )

    @patch("provider_credentials.httpx.get")
    def test_custom_endpoint_rejects_malformed_catalog(self, get):
        for payload in ({}, {"data": [{"name": "missing-id"}]}, {"data": "not-a-list"}):
            get.return_value = httpx.Response(200, json=payload)
            with self.subTest(payload=payload):
                with self.assertRaises(provider_credentials.CredentialValidationError):
                    provider_credentials.validate_provider_key(
                        "custom-test", "secret-test-key",
                        custom_endpoint="https://api.example.com/v1",
                    )

    @patch("provider_credentials.httpx.get")
    def test_custom_endpoint_can_be_explicitly_saved_unverified(self, get):
        state = provider_credentials.validate_provider_key(
            "custom-test", "secret-test-key",
            allow_unverified=True,
            custom_endpoint="https://api.example.com/v1",
        )
        self.assertEqual(state, "unverified")
        get.assert_not_called()

    @patch("provider_credentials.httpx.get")
    def test_modelscope_credential_validation_uses_access_token(self, get):
        get.return_value = httpx.Response(200, json={"data": [{"id": "Qwen/Qwen4-35B-A3B"}]})
        state = provider_credentials.validate_provider_key("modelscope", "modelscope-test-token")
        self.assertEqual(state, "verified")
        args, kwargs = get.call_args
        self.assertEqual(args[0], "https://api-inference.modelscope.cn/v1/models")
        self.assertEqual(kwargs["headers"]["Authorization"], "Bearer modelscope-test-token")
        self.assertFalse(kwargs["follow_redirects"])
        self.assertFalse(kwargs["trust_env"])


if __name__ == "__main__":
    unittest.main()

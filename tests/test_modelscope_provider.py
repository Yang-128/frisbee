import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

import app
import providers


class FakeModelScopeHTTPError(Exception):
    def __init__(self, status_code):
        super().__init__("token must never escape this exception")
        self.status_code = status_code


class ModelScopeDiscoveryTests(unittest.TestCase):
    def _discover(self, page_or_error, strict=True):
        client = SimpleNamespace(
            models=SimpleNamespace(
                list=Mock(side_effect=page_or_error)
                if isinstance(page_or_error, BaseException)
                else Mock(return_value=page_or_error)
            )
        )
        with (
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="modelscope-test-token"),
            patch.object(providers, "get_provider_client", return_value=client),
        ):
            return providers.get_available_models("modelscope", strict=strict)

    def test_exact_verified_image_registry_and_conservative_unknown_default(self):
        page = SimpleNamespace(data=[
            SimpleNamespace(id="Qwen/Qwen4-35B-A3B"),
            SimpleNamespace(id="Qwen/Qwen3.8-27B"),
            SimpleNamespace(id="Qwen/Qwen3.8-2.4T-A95B"),
            SimpleNamespace(id="Acme/vision-tokenizer-chat"),
            SimpleNamespace(id="Acme/phoenix-vlm"),
        ])
        models = self._discover(page)
        by_id = {item["id"]: item for item in models}

        self.assertTrue(by_id["Qwen/Qwen4-35B-A3B"]["capabilities"]["image"])
        self.assertTrue(by_id["Qwen/Qwen3.8-27B"]["capabilities"]["image"])
        self.assertFalse(by_id["Qwen/Qwen3.8-2.4T-A95B"]["capabilities"]["image"])
        self.assertFalse(by_id["Acme/vision-tokenizer-chat"]["capabilities"]["image"])
        self.assertFalse(by_id["Acme/phoenix-vlm"]["capabilities"]["image"])
        self.assertFalse(by_id["Qwen/Qwen4-35B-A3B"]["capabilities"]["tools"])

    def test_authoritative_model_metadata_supports_alternative_names_and_tools(self):
        page = SimpleNamespace(data=[
            SimpleNamespace(
                id="Vendor/phoenix-chat",
                model_extra={
                    "input_modalities": ["text", "image"],
                    "supported_parameters": ["tools"],
                    "context_length": 131072,
                },
            )
        ])
        model = self._discover(page)[0]
        self.assertTrue(model["capabilities"]["image"])
        self.assertTrue(model["capabilities"]["tools"])
        self.assertEqual(model["context_length"], 131072)

    def test_malformed_or_incidental_capability_metadata_defaults_false(self):
        page = SimpleNamespace(data=[
            SimpleNamespace(
                id="Vendor/vision-model",
                model_extra={
                    "input_modalities": "image",
                    "capabilities": {"image": "yes", "tools": "yes"},
                },
            )
        ])
        model = self._discover(page)[0]
        self.assertFalse(model["capabilities"]["image"])
        self.assertFalse(model["capabilities"]["tools"])

    def test_metadata_only_image_flag_is_explicitly_supported(self):
        page = SimpleNamespace(data=[
            SimpleNamespace(
                id="vendor/oddly-named-model",
                model_extra={"capabilities": {"image": True}},
            )
        ])
        self.assertTrue(self._discover(page)[0]["capabilities"]["image"])

    def test_valid_empty_catalog_is_not_an_error(self):
        self.assertEqual(self._discover(SimpleNamespace(data=[])), [])

    def test_malformed_page_and_missing_model_identifiers_are_errors(self):
        for malformed in (
            SimpleNamespace(),
            SimpleNamespace(data=None),
            SimpleNamespace(data="not-a-list"),
            SimpleNamespace(data=[SimpleNamespace(name="model-without-id")]),
            SimpleNamespace(data=[object()]),
        ):
            with self.subTest(malformed=malformed):
                with self.assertRaises(providers.ModelScopeDiscoveryError) as raised:
                    self._discover(malformed)
                self.assertEqual(raised.exception.status_code, 502)
                self.assertNotIn("modelscope-test-token", raised.exception.safe_message)

    def test_upstream_http_statuses_are_preserved_without_exception_text(self):
        for status in (401, 403, 402, 429, 500):
            with self.subTest(status=status):
                with self.assertRaises(providers.ModelScopeDiscoveryError) as raised:
                    self._discover(FakeModelScopeHTTPError(status))
                self.assertEqual(raised.exception.status_code, status)
                self.assertIn("ModelScope", raised.exception.safe_message)
                self.assertNotIn("token", raised.exception.safe_message.lower())

    def test_timeout_and_connection_errors_have_distinct_statuses(self):
        TimeoutErrorForTest = type("APITimeoutError", (Exception,), {})
        ConnectionErrorForTest = type("APIConnectionError", (Exception,), {})
        for error, status in (
            (TimeoutErrorForTest("credential-text"), 504),
            (ConnectionErrorForTest("credential-text"), 502),
        ):
            with self.subTest(error=type(error).__name__):
                with self.assertRaises(providers.ModelScopeDiscoveryError) as raised:
                    self._discover(error)
                self.assertEqual(raised.exception.status_code, status)
                self.assertNotIn("credential-text", raised.exception.safe_message)

    def test_only_explicitly_advertised_pagination_is_followed(self):
        first = SimpleNamespace(id="Qwen/Qwen4-35B-A3B")
        second = SimpleNamespace(id="Qwen/Qwen3.8-27B")
        page = SimpleNamespace(
            data=[first],
            has_more=True,
            auto_paging_iter=Mock(return_value=iter([first, second])),
        )
        models = self._discover(page)
        self.assertEqual(
            [item["id"] for item in models],
            ["Qwen/Qwen4-35B-A3B", "Qwen/Qwen3.8-27B"],
        )
        page.auto_paging_iter.assert_called_once_with()

    def test_modelscope_tool_capability_is_selected_model_specific(self):
        records = [
            {"id": "model-with-tools", "capabilities": {"tools": True, "image": False}},
            {"id": "model-without-tools", "capabilities": {"tools": False, "image": False}},
        ]
        with (
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "get_available_models", return_value=records),
        ):
            supported = providers.get_provider_model_capabilities(
                "modelscope", "model-with-tools"
            )
            unsupported = providers.get_provider_model_capabilities(
                "modelscope", "model-without-tools"
            )
            unknown = providers.get_provider_model_capabilities(
                "modelscope", "missing-model"
            )
        self.assertTrue(supported["tools"])
        self.assertFalse(unsupported["tools"])
        self.assertFalse(unknown["available"])
        self.assertFalse(unknown["tools"])

    def test_modelscope_discovery_is_strict_even_without_strict_argument(self):
        with self.assertRaises(providers.ModelScopeDiscoveryError) as raised:
            self._discover(FakeModelScopeHTTPError(401), strict=False)
        self.assertEqual(raised.exception.status_code, 401)

    def test_discover_free_models_uses_strict_modelscope_behavior(self):
        expected = providers.ModelScopeDiscoveryError(
            429, "ModelScope rate-limited model discovery. Try again later."
        )
        with patch.object(
            providers, "get_available_models", side_effect=expected
        ) as discover:
            with self.assertRaises(providers.ModelScopeDiscoveryError):
                providers.discover_free_models("modelscope")
        discover.assert_called_once_with("modelscope", strict=True)

    def test_free_model_route_returns_upstream_status_and_available_classification(self):
        config = {
            "name": "ModelScope",
            "custom_api": False,
            "catalog_type": "available",
            "setup_url": None,
        }
        with (
            patch.object(app, "provider_config", return_value=config),
            patch.object(app, "provider_enabled", return_value=True),
            patch.object(
                app, "discover_free_models",
                side_effect=providers.ModelScopeDiscoveryError(429, "ModelScope rate-limited model discovery."),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                app.check_free_models("modelscope")
        self.assertEqual(raised.exception.status_code, 429)
        self.assertIn("ModelScope", raised.exception.detail)

        account_models = [{"id": "account/model", "capabilities": {"tools": False, "image": False}}]
        with (
            patch.object(app, "provider_config", return_value=config),
            patch.object(app, "provider_enabled", return_value=True),
            patch.object(app, "discover_free_models", return_value=account_models),
            patch.object(app, "provider_key", return_value="token"),
        ):
            response = app.check_free_models("modelscope")
        self.assertEqual(response["catalog_type"], "available")
        self.assertEqual(response["models"], account_models)
        self.assertNotIn("free_tier", response["models"][0])

    def test_provider_status_preserves_modelscope_error_without_blocking_other_providers(self):
        config = {
            "name": "ModelScope",
            "default_model": "Qwen/Qwen4-35B-A3B",
            "custom_api": False,
            "catalog_type": "available",
        }
        with (
            patch.object(app, "all_provider_configs", return_value={"modelscope": config}),
            patch.object(app, "provider_enabled", return_value=True),
            patch.object(
                app, "get_available_models",
                side_effect=providers.ModelScopeDiscoveryError(
                    403, "ModelScope denied access to the account model catalog."
                ),
            ) as discover,
            patch.object(app, "credential_status", return_value={"configured": True}),
        ):
            response = app.provider_status()
        self.assertEqual(len(response), 1)
        self.assertEqual(response[0]["models"], [])
        self.assertEqual(
            response[0]["catalog_error"],
            {
                "status_code": 403,
                "detail": "ModelScope denied access to the account model catalog.",
            },
        )
        self.assertEqual(discover.call_args.kwargs["strict"], True)


if __name__ == "__main__":
    unittest.main()

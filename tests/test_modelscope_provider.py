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
        # Each test supplies a different fake response while using the same
        # sentinel token. Do not let a prior test's successful catalog mask it.
        with providers._model_catalog_cache_lock:
            providers._model_catalog_cache.clear()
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


    def test_catalog_cache_outage_fallback_and_parallel_provider_status(self):
        providers._model_catalog_cache.clear()
        config = {
            "name": "Groq",
            "default_model": "known-chat-model",
            "recommended": ["known-chat-model"],
        }
        page = SimpleNamespace(data=[
            SimpleNamespace(id="known-chat-model", context_window=8192, active=True)
        ])
        listing = Mock(return_value=page)
        client = SimpleNamespace(models=SimpleNamespace(list=listing))
        with (
            patch.object(providers, "provider_config", return_value=config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="catalog-key"),
            patch.object(providers, "get_provider_client", return_value=client),
            patch.object(providers.time, "monotonic", return_value=100.0),
        ):
            first = providers.get_available_models("groq")
            second = providers.get_available_models("groq")
        self.assertEqual(first, second)
        self.assertEqual(listing.call_count, 1)

        with (
            patch.object(providers, "provider_config", return_value=config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="catalog-key"),
            patch.object(providers, "get_provider_client", return_value=client),
            patch.object(
                providers.time, "monotonic",
                return_value=100.0 + providers._model_catalog_cache_ttl_seconds + 1,
            ),
        ):
            providers.get_available_models("groq")
        self.assertEqual(listing.call_count, 2)
        providers._model_catalog_cache.clear()

        # A model selected from a prior successful OpenRouter account catalog
        # remains text-usable through a bounded stale-if-error window. Stale
        # capability metadata is never reused for tools or images.
        import hashlib
        openrouter_key = "previous-openrouter-key"
        openrouter_model = "vendor/previously-listed-chat"
        cache_key = (
            "openrouter",
            hashlib.sha256(openrouter_key.encode("utf-8")).hexdigest(),
        )
        providers._model_catalog_cache[cache_key] = {
            "stored_at": 0.0,
            "expires_at": 99.0,
            "stale_expires_at": 200.0,
            "models": [{
                "id": openrouter_model,
                "capabilities": {"text": True, "tools": True, "image": True},
            }],
        }
        openrouter_config = {
            "name": "OpenRouter",
            "default_model": "",
            "recommended": [],
        }
        with (
            patch.object(providers, "provider_config", return_value=openrouter_config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value=openrouter_key),
            patch.object(providers.time, "monotonic", return_value=100.0),
            patch.object(providers, "httpx") as mocked_httpx,
        ):
            mocked_httpx.get.side_effect = TimeoutError("OpenRouter catalog timeout")
            stale_status_models = providers.get_available_models("openrouter")
        self.assertEqual(
            [item["id"] for item in stale_status_models], [openrouter_model]
        )
        with (
            patch.object(providers, "provider_config", return_value=openrouter_config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value=openrouter_key),
            patch.object(providers.time, "monotonic", return_value=100.0),
            patch.object(
                providers, "get_available_models",
                side_effect=TimeoutError("OpenRouter catalog timeout"),
            ),
        ):
            stale_caps = providers.get_provider_model_capabilities(
                "openrouter", openrouter_model
            )
        self.assertEqual(
            stale_caps, {"available": True, "tools": False, "image": False}
        )
        with (
            patch.object(providers, "provider_config", return_value=openrouter_config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value=openrouter_key),
            patch.object(providers.time, "monotonic", return_value=201.0),
            patch.object(
                providers, "get_available_models",
                side_effect=TimeoutError("OpenRouter catalog timeout"),
            ),
        ):
            with self.assertRaises(TimeoutError):
                providers.get_provider_model_capabilities(
                    "openrouter", openrouter_model
                )
        providers._model_catalog_cache.clear()

        failures = (
            TimeoutError("catalog timeout"),
            ConnectionError("catalog disconnected"),
            FakeModelScopeHTTPError(429),
            ValueError("malformed catalog"),
        )
        for failure in failures:
            with self.subTest(failure=type(failure).__name__):
                with (
                    patch.object(providers, "provider_config", return_value=config),
                    patch.object(providers, "provider_enabled", return_value=True),
                    patch.object(providers, "provider_key", return_value="inference-key"),
                    patch.object(providers, "get_available_models", side_effect=failure),
                ):
                    caps = providers.get_provider_model_capabilities(
                        "groq", "known-chat-model"
                    )
                self.assertEqual(
                    caps, {"available": True, "tools": False, "image": False}
                )

        # The models.dev directory is also optional for an external gateway.
        # A configured default remains text-usable when that metadata source
        # is offline, but its unverified tool/image flags stay disabled.
        gateway_model = "vendor/gateway-chat-model"
        gateway_config = {
            "name": "Vercel AI Gateway",
            "default_model": "",
            "recommended": [],
        }
        with (
            patch.object(providers, "provider_config", return_value=gateway_config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="gateway-inference-key"),
            patch.object(
                providers, "public_catalog",
                side_effect=TimeoutError("models.dev directory unavailable"),
            ),
        ):
            gateway_caps = providers.get_provider_model_capabilities(
                "vercel", gateway_model
            )
        self.assertEqual(
            gateway_caps, {"available": True, "tools": False, "image": False}
        )

        # Built-in providers do not get the external-gateway allowance:
        # discovery failure cannot authorize a model absent from their
        # configured default/recommended set.
        with (
            patch.object(providers, "provider_config", return_value=config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="inference-key"),
            patch.object(providers, "get_available_models", side_effect=TimeoutError("offline")),
        ):
            with self.assertRaises(TimeoutError):
                providers.get_provider_model_capabilities(
                    "groq", "unconfigured-chat-model"
                )

        # A valid authoritative response that excludes the model is different
        # from a network failure and must remain a hard rejection.
        with (
            patch.object(providers, "provider_config", return_value=config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "provider_key", return_value="inference-key"),
            patch.object(providers, "get_available_models", return_value=[]),
        ):
            excluded = providers.get_provider_model_capabilities(
                "groq", "known-chat-model"
            )
        self.assertEqual(
            excluded, {"available": False, "tools": False, "image": False}
        )

        # ModelScope account catalog/authentication errors remain explicit.
        modelscope_error = providers.ModelScopeDiscoveryError(
            429, "ModelScope rate-limited model discovery."
        )
        with (
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "get_available_models", side_effect=modelscope_error),
        ):
            with self.assertRaises(providers.ModelScopeDiscoveryError) as raised:
                providers.get_provider_model_capabilities(
                    "modelscope", "Qwen/Qwen4-35B-A3B"
                )
        self.assertEqual(raised.exception.status_code, 429)

        # Custom profiles retain locally configured capabilities.
        custom_config = {
            "custom_api": True,
            "custom_record": {
                "model_ids": ["custom/model-v1"],
                "supports_tools": True,
                "supports_image": False,
            },
        }
        with (
            patch.object(providers, "provider_config", return_value=custom_config),
            patch.object(providers, "provider_enabled", return_value=True),
            patch.object(providers, "get_available_models") as discover,
        ):
            local_caps = providers.get_provider_model_capabilities(
                "custom-test", "custom/model-v1"
            )
        self.assertEqual(
            local_caps, {"available": True, "tools": True, "image": False}
        )
        discover.assert_not_called()

        # A barrier proves independent catalogs are started concurrently.
        import threading
        barrier = threading.Barrier(2)
        discover = Mock(side_effect=lambda *args, **kwargs: (
            barrier.wait(timeout=5), [{"id": args[0]}]
        )[1])
        configs = {
            "gateway-one": {"name": "Gateway One", "default_model": "one-model"},
            "gateway-two": {"name": "Gateway Two", "default_model": "two-model"},
        }
        with (
            patch.object(app, "all_provider_configs", return_value=configs),
            patch.object(app, "provider_enabled", return_value=True),
            patch.object(app, "get_available_models", discover),
            patch.object(app, "provider_preference", return_value={"mode": "enabled"}),
            patch.object(app, "credential_status", return_value={"configured": True}),
        ):
            statuses = app.provider_status()
        self.assertEqual([item["id"] for item in statuses], list(configs))
        self.assertEqual(discover.call_count, 2)


if __name__ == "__main__":
    unittest.main()

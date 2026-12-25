import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app
import storage
from provider_ranking import evaluate, groq_limits, router_limit
from providers import (
    PROVIDERS, discover_free_models, free_chat_models, free_plan_ids,
    get_available_models, is_developer_only_model, is_non_chat_model, is_free_model,
    is_supported_chat_model, openrouter_chat_models, rank_models,
 )


class CapabilityTests(unittest.TestCase):
    def test_openrouter_catalog_retains_free_text_and_vision_chat_models(self):
        base = {
            "id": "example:free",
            "pricing": {"prompt": "0", "completion": "0"},
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "context_length": 32000,
            "supported_parameters": ["tools"],
        }
        results = free_chat_models([
            base,
            {**base, "id": "image-priced:free",
             "pricing": {"prompt": "0", "completion": "0", "image": "0.002"}},
            {**base, "id": "request-priced:free",
             "pricing": {"prompt": "0", "completion": "0", "request": "1"}},
            {**base, "id": "paid:free",
             "pricing": {"prompt": "0.1", "completion": "0"}},
            {**base, "id": "no-tools:free", "supported_parameters": []},
            {**base, "id": "image-output:free",
             "architecture": {"input_modalities": ["text"], "output_modalities": ["image"]}},
            {**base, "id": "text-image-output:free",
             "architecture": {"input_modalities": ["text", "image"], "output_modalities": ["text", "image"]}},
        ])

        by_id = {model["id"]: model for model in results}
        self.assertEqual(set(by_id), {"example:free", "image-priced:free", "text-image-output:free"})
        self.assertTrue(by_id["example:free"]["capabilities"]["tools"])
        self.assertTrue(by_id["example:free"]["capabilities"]["image"])
        self.assertFalse(by_id["image-priced:free"]["capabilities"]["image"])
        self.assertEqual(by_id["example:free"]["context_length"], 32000)

    def test_free_model_validation_requires_current_provider_free_listing(self):
        free = [{"id": "provider/free-chat:free"}]
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.discover_free_models", return_value=free),
        ):
            self.assertTrue(is_free_model("openrouter", "provider/free-chat:free"))
            self.assertFalse(is_free_model("openrouter", "provider/paid-chat"))
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.discover_free_models", side_effect=RuntimeError("directory unavailable")),
        ):
            self.assertFalse(is_free_model("openrouter", "provider/free-chat:free"))

    def test_gemini_requires_both_free_input_and_output(self):
        section = "## Example\n*[`gemini-example`](/model)*\n* Free Tier\n* Input price\n* Free of charge\n* Output price\n* Free of charge\n"
        paid = section.replace("gemini-example", "paid").replace("Output price\n* Free of charge", "Output price\n* Not available")
        self.assertEqual(free_plan_ids("gemini", paid + section), ["gemini-example"])

    def test_gemini_catalog_includes_live_general_chat_models(self):
        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"models": [
                    {"name": "models/gemini-3.5-flash-lite-001",
                     "baseModelId": "gemini-3.5-flash-lite",
                     "displayName": "Gemini 3.5 Flash-Lite",
                     "inputTokenLimit": 100000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.6-flash",
                     "baseModelId": "gemini-3.6-flash",
                     "displayName": "Gemini 3.6 Flash",
                     "inputTokenLimit": 100000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-4-hydrogen",
                     "baseModelId": "gemini-4-hydrogen",
                     "displayName": "Gemini 4 Hydrogen",
                     "inputTokenLimit": 1000000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-4-carbon",
                     "baseModelId": "gemini-4-carbon",
                     "displayName": "Gemini 4 Carbon",
                     "inputTokenLimit": 1000000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemma-4-26b-a4b-it",
                     "baseModelId": "gemma-4-26b-a4b-it",
                     "displayName": "Gemma 4 26B A4B IT",
                     "inputTokenLimit": 256000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-flash",
                     "baseModelId": "gemini-3.8-flash",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-flash-preview-04-01",
                     "baseModelId": "gemini-3.8-flash",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-flash-lite",
                     "baseModelId": "gemini-3.8-flash-lite",
                     "displayName": "Gemini 3.8 Flash-Lite",
                     "inputTokenLimit": 256000,
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.7-flash",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-live",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.8-flash-tts",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-3.1-flash-image",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-embedding-001",
                     "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/gemini-2.5-flash",
                     "supportedGenerationMethods": ["countTokens"]},
                ]}

        from types import SimpleNamespace

        compatible_ids = {
            "gemini-3.5-flash-lite", "gemini-3.6-flash",
            "gemini-3.8-flash-lite",
            "gemma-4-26b-a4b-it",
        }
        class CompatibilityPage:
            def auto_paging_iter(self):
                return iter([
                    SimpleNamespace(id=model_id)
                    for model_id in compatible_ids
                ])

        client = SimpleNamespace(models=SimpleNamespace(
            list=lambda: CompatibilityPage()
        ))

        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="test-key"),
            patch("providers.get_provider_client", return_value=client),
            patch("providers.httpx.get", return_value=Response()),
        ):
            models = get_available_models("gemini")

        by_id = {model["id"]: model for model in models}
        self.assertEqual(set(by_id), {
            "gemini-3.5-flash-lite", "gemini-3.6-flash",
            "gemini-3.8-flash-lite",
            "gemma-4-26b-a4b-it",
        })
        self.assertNotIn("gemini-4-carbon", by_id)
        self.assertNotIn("gemini-4-hydrogen", by_id)
        self.assertTrue(by_id["gemma-4-26b-a4b-it"]["capabilities"]["tools"])
        self.assertTrue(by_id["gemma-4-26b-a4b-it"]["capabilities"]["image"])
        self.assertTrue(is_non_chat_model("gemini-3.8-flash-tts"))
        self.assertTrue(is_non_chat_model("text-embedding-model"))

    def test_general_free_models_api_filters_hydrogen_even_if_discovery_returns_it(self):
        with (
            patch("app.provider_enabled", return_value=True),
            patch("app.discover_free_models", return_value=[{
                "id": "models/google/gemini-4-hydrogen:free",
                "name": "Hydrogen", "free": True,
                "capabilities": {"tools": True},
            }]),
        ):
            result = app.check_free_models("gemini")
        self.assertEqual(result["models"], [])
        self.assertEqual(result["provider"], "gemini")

    def test_hydrogen_identity_is_restricted_across_all_alias_forms(self):
        for alias in (
            "gemini-4-hydrogen", "models/gemini-4-hydrogen",
            "google/gemini-4-hydrogen", "google/gemini-4-hydrogen:free",
            "models/google/gemini-4-hydrogen:free",
        ):
            self.assertTrue(is_developer_only_model(alias), alias)
            self.assertFalse(is_supported_chat_model("gemini", alias), alias)

    def test_provider_filter_keeps_dynamic_general_models_and_hides_specialists(self):
        self.assertEqual(
            PROVIDERS["gemini"]["default_model"],
            "gemini-3.5-flash-lite",
        )
        for model_id in (
            "gemini-3.5-flash-lite", "gemini-3.6-flash",
            "gemini-3.8-flash-lite", "gemini-4-carbon",
            "gemini-3.1-pro-preview", "gemma-4-26b-a4b-it",
        ):
            self.assertTrue(is_supported_chat_model("gemini", model_id), model_id)
        self.assertFalse(is_supported_chat_model("gemini", "gemini-4-hydrogen"))
        for model_id in (
            "gemini-3.8-flash", "gemini-3.7-flash",
            "gemini-3.8-live", "gemini-3.1-flash-image",
            "gemini-embedding-001",
        ):
            self.assertFalse(is_supported_chat_model("gemini", model_id), model_id)

        for model_id in (
            "openai/gpt-oss-120b", "meta-llama/llama-3.3-70b-versatile",
            "minimaxai/minimax-m2.7", "qwen/qwen3.8-27b",
        ):
            self.assertTrue(is_supported_chat_model("groq", model_id), model_id)
        for model_id in ("whisper-large-v3", "canopylabs/orpheus-v1-english", "llama-guard-3-8b"):
            self.assertFalse(is_supported_chat_model("groq", model_id), model_id)
        self.assertTrue(is_supported_chat_model("groq", "acme/livecode-instruct"))

    def test_groq_catalog_includes_all_active_chat_models(self):
        from types import SimpleNamespace

        listed = [
            SimpleNamespace(id="openai/gpt-oss-120b", active=True, context_window=131072),
            SimpleNamespace(id="llama-3.3-70b-versatile", active=True, context_window=131072),
            SimpleNamespace(id="minimaxai/minimax-m2.7", active=True, context_window=196608),
            SimpleNamespace(id="qwen/qwen3.6-27b", active=True, context_window=131072),
            SimpleNamespace(id="qwen/qwen3.8-27b", active=True, context_window=131072),
            SimpleNamespace(id="meta-models/muse-spark-open", active=True, context_window=131072),
            SimpleNamespace(id="whisper-large-v3", active=True, context_window=0),
            SimpleNamespace(id="llama-guard-3-8b", active=True, context_window=8192),
            SimpleNamespace(id="inactive-chat-model", active=False, context_window=8192),
        ]
        client = SimpleNamespace(models=SimpleNamespace(
            list=lambda: SimpleNamespace(data=listed)
        ))

        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="test-key"),
            patch("providers.get_provider_client", return_value=client),
        ):
            models = get_available_models("groq")

        by_id = {model["id"]: model for model in models}
        self.assertEqual(set(by_id), {
            "openai/gpt-oss-120b", "llama-3.3-70b-versatile",
            "minimaxai/minimax-m2.7", "qwen/qwen3.6-27b",
            "qwen/qwen3.8-27b", "meta-models/muse-spark-open",
        })
        self.assertTrue(all(model["capabilities"]["tools"] for model in models))
        self.assertTrue(by_id["qwen/qwen3.6-27b"]["capabilities"]["image"])
        self.assertTrue(by_id["qwen/qwen3.8-27b"]["capabilities"]["image"])
        self.assertTrue(by_id["meta-models/muse-spark-open"]["capabilities"]["image"])

    def test_unconfigured_gemini_free_discovery_includes_current_models(self):
        page = "\n".join(
            f"## {model}\n*[" + chr(96) + model + chr(96) + "](/model)*\n* Free Tier\n"
            "* Input price\n* Free of charge\n"
            "* Output price\n* Free of charge"
            for model in (
                "gemini-3.5-flash-lite", "gemini-3.6-flash",
                "gemini-3.8-flash-lite", "gemini-3.8-flash", "gemini-3.7-flash",
                "gemini-3.1-flash-image", "gemini-4-hydrogen",
                "gemma-4-26b-a4b-it",
            )
        )

        class Page:
            text = page

        with (
            patch("providers.public_catalog", return_value=Page()),
            patch("providers.provider_key", return_value=""),
        ):
            models = discover_free_models("gemini")

        ids = {model["id"] for model in models}
        self.assertEqual(ids, {
            "gemini-3.5-flash-lite", "gemini-3.6-flash",
            "gemini-3.8-flash-lite",
            "gemma-4-26b-a4b-it",
        })
        self.assertTrue(all(model["capabilities"]["tools"] for model in models))

    def test_openrouter_authenticated_catalog_excludes_paid_chat_models(self):
        data = [
            {
                "id": "provider/free-chat:free",
                "name": "Free Chat",
                "pricing": {"prompt": "0", "completion": "0", "request": "0"},
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["tools"],
                "context_length": 128000,
            },
            {
                "id": "provider/free-text-paid-image:free",
                "name": "Free text, paid image input",
                "pricing": {"prompt": "0", "completion": "0", "image": "0.002"},
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["tools"],
                "context_length": 64000,
            },
            {
                "id": "provider/paid-vision-chat",
                "name": "Paid Vision Chat",
                "pricing": {"prompt": "0.15", "completion": "0.60", "image": "0.003"},
                "architecture": {
                    "input_modalities": ["text", "image"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["tools"],
                "context_length": 256000,
            },
            {
                "id": "provider/text-no-tools",
                "pricing": {"prompt": "0", "completion": "0"},
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["temperature"],
            },
            {
                "id": "provider/expired-chat",
                "pricing": {"prompt": "0", "completion": "0"},
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["tools"],
                "expiration_date": "2025-01-01",
            },
            {
                "id": "provider/future-retirement",
                "pricing": {"prompt": "0.1", "completion": "0.2"},
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["text"],
                },
                "supported_parameters": ["tools"],
                "expiration_date": (date.today() + timedelta(days=30)).isoformat(),
            },
            {
                "id": "provider/image-generator",
                "pricing": {"prompt": "0", "completion": "0"},
                "architecture": {
                    "input_modalities": ["text"],
                    "output_modalities": ["image"],
                },
                "supported_parameters": ["tools"],
            },
        ]

        class Response:
            def raise_for_status(self):
                return None

            def json(self):
                return {"data": data}

        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="test-key"),
            patch("providers.httpx.get", return_value=Response()) as request,
        ):
            models = get_available_models("openrouter")

        by_id = {model["id"]: model for model in models}
        self.assertEqual(set(by_id), {
            "provider/free-chat:free", "provider/free-text-paid-image:free",
        })
        self.assertTrue(by_id["provider/free-chat:free"]["free"])
        self.assertTrue(by_id["provider/free-text-paid-image:free"]["free"])
        self.assertFalse(by_id["provider/free-text-paid-image:free"]["capabilities"]["image"])
        self.assertEqual(
            request.call_args.kwargs["params"],
            {"supported_parameters": "tools", "output_modalities": "text"},
        )

        free_models = free_chat_models(data)
        free_by_id = {model["id"]: model for model in free_models}
        self.assertEqual(
            set(free_by_id),
            {"provider/free-chat:free", "provider/free-text-paid-image:free"},
        )
        self.assertFalse(
            free_by_id["provider/free-text-paid-image:free"]["capabilities"]["image"]
        )

    def test_paid_openrouter_models_are_not_returned_by_default(self):
        model = {
            "id": "provider/paid-vision",
            "pricing": {"prompt": "0.1", "completion": "0.2", "image": "0.01"},
            "architecture": {
                "input_modalities": ["text", "image"],
                "output_modalities": ["text"],
            },
            "supported_parameters": ["tools"],
        }
        self.assertEqual(openrouter_chat_models([model]), [])
        # Explicit non-user analysis mode remains available for catalog tests.
        result = openrouter_chat_models([model], free_only=False)
        self.assertEqual(len(result), 1)
        self.assertTrue(result[0]["capabilities"]["image"])
        self.assertFalse(result[0]["free"])

    def test_groq_uses_free_limits_table_and_excludes_audio(self):
        page = "<table><tr><th>Free Plan Limits</th></tr></table><table><tr><td>chat</td></tr><tr><td>whisper-large</td></tr></table><table><tr><td>paid</td></tr></table>"
        self.assertEqual(free_plan_ids("groq", page), ["chat"])

    def test_practical_default_prefers_tools_over_context_size(self):
        text = {"id": "large", "context_length": 200000, "capabilities": {"text": True}}
        agent = {"id": "agent", "context_length": 32000, "capabilities": {"tools": True}}
        self.assertEqual(rank_models([text, agent], "openrouter")[0]["id"], "agent")

    def test_provider_score_balances_features_and_the_tighter_daily_limit(self):
        model = {"tool_call": True, "reasoning": True}
        limited, _ = evaluate(model, 1000, 10000)
        equivalent, _ = evaluate(model, 5, None)
        generous, _ = evaluate(model, 1000, None)
        unknown, _ = evaluate(model, None, None)
        plain, _ = evaluate({}, 1000, None)
        self.assertEqual(limited, equivalent)
        self.assertGreater(generous, limited)
        self.assertGreater(generous, plain)
        self.assertFalse(unknown[0])

    def test_quota_parsing_uses_named_columns_and_no_purchase_tier(self):
        page = "<table><tr><th>Free Plan Limits</th></tr><tr><th>MODEL ID</th><th>TPD</th><th>RPD</th></tr></table><table><tr><td>demo</td><td>2.5K</td><td>100</td></tr></table>"
        self.assertEqual(groq_limits(page)["demo"], (100, 2500))
        self.assertEqual(router_limit("| Less than 10 | 20 | 50 |\n| At least 10 | 20 | 1000 |"), 50)
        self.assertIsNone(router_limit("missing table"))

    def test_document_navigation_preserves_dotted_folders(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(app, "DOCUMENTS_ROOT", Path(folder).resolve()):
            (Path(folder) / "Drafts.v2" / "Notes").mkdir(parents=True)
            self.assertEqual(app.browse_documents("Drafts.v2/Notes")["parent"], "Drafts.v2")
            self.assertEqual(app.browse_documents("Drafts.v2")["parent"], "")
            self.assertIsNone(app.browse_documents()["parent"])

    def test_legacy_disabled_tools_remain_available(self):
        definitions = [{"function": {"name": n}} for n in ("first", "second")]
        with tempfile.TemporaryDirectory() as directory, patch.object(
            storage, "DB_PATH", Path(directory) / "test.db"
        ), patch.object(app, "get_all_tool_definitions", return_value=definitions):
            storage.init_db()
            storage.set_tools_enabled(["first", "second"], False)
            self.assertTrue(all(tool["enabled"] for tool in app.tools_status()))

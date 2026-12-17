import unittest
from unittest.mock import patch

import model_routing


class AdaptiveModelRoutingTests(unittest.TestCase):
    def tearDown(self):
        model_routing.clear_model_route_cache()

    def candidates(self, deepseek=True):
        models = {
            "gemini": [{
                "id": "gemini-3.5-flash-lite",
                "name": "Gemini 3.5 Flash-Lite",
                "context_length": 32000,
                "capabilities": {"text": True, "tools": True, "image": True, "document": True},
            }],
            "groq": [{
                "id": "openai/gpt-oss-20b",
                "name": "GPT OSS 20B",
                "context_length": 131072,
                "capabilities": {"text": True, "tools": True, "image": False, "document": False},
            }],
            "openrouter": [],
        }
        if deepseek:
            models["openrouter"].append({
                "id": "deepseek/deepseek-v3.2-1214:free",
                "name": "DeepSeek V3.2 1214",
                "context_length": 160000,
                "capabilities": {"text": True, "tools": True, "image": True, "document": True},
            })
        return models

    def route(self, message, models, **kwargs):
        with (
            patch.object(model_routing, "provider_enabled", return_value=True),
            patch.object(model_routing, "provider_key", return_value="configured-key"),
            patch.object(
                model_routing, "discover_free_models",
                side_effect=lambda provider: models.get(provider, []),
            ),
        ):
            model_routing.clear_model_route_cache()
            return model_routing.resolve_model_route(message, **kwargs)

    def test_everyday_request_uses_lightweight_model(self):
        result = self.route("What is the capital of France?", self.candidates())
        self.assertEqual(result["complexity"], "simple")
        self.assertEqual(result["model"], "gemini-3.5-flash-lite")

    def test_complex_request_prefers_live_deepseek_1214_variant(self):
        result = self.route(
            "Compare, analyze, and evaluate these architectures, then explain the trade-offs.",
            self.candidates(),
        )
        self.assertEqual(result["complexity"], "complex")
        self.assertEqual(result["model"], "deepseek/deepseek-v3.2-1214:free")
        self.assertEqual(result["provider"], "openrouter")

    def test_attachments_are_classified_as_complex(self):
        self.assertEqual(
            model_routing.classify_request_complexity("Describe this.", has_images=True),
            "complex",
        )
        self.assertEqual(
            model_routing.classify_request_complexity("Summarize this.", has_document=True),
            "complex",
        )

    def test_image_request_filters_models_without_vision(self):
        result = self.route(
            "What is in this picture?",
            self.candidates(deepseek=False),
            has_images=True,
        )
        self.assertEqual(result["provider"], "gemini")

    def test_document_text_remains_eligible_for_non_document_modality_models(self):
        result = self.route(
            "Summarize the attached report.",
            self.candidates(deepseek=False),
            has_document=True,
        )
        self.assertEqual(result["complexity"], "complex")
        self.assertEqual(result["model"], "openai/gpt-oss-20b")
        self.assertEqual(result["provider"], "groq")

    def test_non_deepseek_1214_name_does_not_get_deepseek_preference(self):
        models = self.candidates(deepseek=False)
        models["openrouter"] = [{
            "id": "community/other-model-1214:free",
            "name": "Other Model",
            "context_length": 262144,
            "capabilities": {"text": True, "tools": True},
        }]
        result = self.route("Research and compare the alternatives in depth.", models)
        self.assertEqual(result["model"], "openai/gpt-oss-20b")
        self.assertEqual(result["provider"], "groq")

    def test_complex_request_uses_available_stronger_model_without_deepseek(self):
        result = self.route(
            "Research and compare the alternatives in depth.",
            self.candidates(deepseek=False),
        )
        self.assertEqual(result["complexity"], "complex")
        self.assertEqual(result["model"], "openai/gpt-oss-20b")

    def test_auto_route_fails_when_no_provider_is_configured(self):
        with (
            patch.object(model_routing, "provider_enabled", return_value=False),
            patch.object(model_routing, "provider_key", return_value=""),
        ):
            model_routing.clear_model_route_cache()
            with self.assertRaisesRegex(ValueError, "Configure Groq, Gemini, or OpenRouter"):
                model_routing.resolve_model_route("Hello.")

    def test_cached_routes_refresh_when_provider_is_disabled(self):
        models = self.candidates(deepseek=False)
        enabled = {"gemini": True, "groq": True, "openrouter": True}
        with (
            patch.object(
                model_routing, "provider_enabled",
                side_effect=lambda provider: enabled.get(provider, False),
            ),
            patch.object(model_routing, "provider_key", return_value="configured-key"),
            patch.object(
                model_routing, "discover_free_models",
                side_effect=lambda provider: models.get(provider, []),
            ),
        ):
            model_routing.clear_model_route_cache()
            first = model_routing.resolve_model_route("What is the capital of France?")
            enabled["gemini"] = False
            second = model_routing.resolve_model_route("What is the capital of France?")
        self.assertEqual(first["provider"], "gemini")
        self.assertEqual(second["provider"], "groq")

    def test_long_multi_part_request_is_complex(self):
        message = " ".join(
            ["Please review this plan"] + ["and explain each dependency and consequence"] * 8
        )
        self.assertEqual(model_routing.classify_request_complexity(message), "complex")


if __name__ == "__main__":
    unittest.main()

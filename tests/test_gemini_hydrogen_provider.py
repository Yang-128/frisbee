"""Hydrogen is developer-only and must never enter ordinary provider discovery."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from providers import get_available_models, is_developer_only_model


class GeminiHydrogenProviderTests(unittest.TestCase):
    @patch("providers.httpx.get")
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_hydrogen_is_excluded_from_general_gemini_model_catalog(self, enabled, key, get):
        response = Mock()
        response.json.return_value = {"models": [
            {"name": "models/gemini-4-hydrogen-001",
             "baseModelId": "gemini-4-hydrogen",
             "displayName": "Gemini 4 Hydrogen",
             "inputTokenLimit": 1_048_576,
             "supportedGenerationMethods": ["generateContent"]},
            {"name": "models/gemini-3.5-flash-lite",
             "baseModelId": "gemini-3.5-flash-lite",
             "displayName": "Gemini 3.5 Flash-Lite",
             "inputTokenLimit": 1_000_000,
             "supportedGenerationMethods": ["generateContent"]},
        ]}
        get.return_value = response
        compatible_ids = {"gemini-4-hydrogen", "gemini-3.5-flash-lite"}

        class CompatibilityPage:
            def auto_paging_iter(self):
                return iter(SimpleNamespace(id=item) for item in compatible_ids)

        client = SimpleNamespace(models=SimpleNamespace(
            list=lambda: CompatibilityPage()
        ))
        with patch("providers.get_provider_client", return_value=client):
            available = get_available_models("gemini", strict=True)
        ids = {item["id"] for item in available}
        self.assertNotIn("gemini-4-hydrogen", ids)
        self.assertIn("gemini-3.5-flash-lite", ids)
        self.assertTrue(all(not is_developer_only_model(item) for item in ids))

    def test_hydrogen_aliases_are_recognized_independent_of_provider_namespace(self):
        for alias in (
            "gemini-4-hydrogen",
            "models/gemini-4-hydrogen",
            "google/gemini-4-hydrogen",
            "google/gemini-4-hydrogen:free",
            "models/google/gemini-4-hydrogen:free",
        ):
            with self.subTest(alias=alias):
                self.assertTrue(is_developer_only_model(alias))

    def test_normal_gemini_supported_model_predicate_denies_hydrogen(self):
        from providers import is_supported_chat_model
        self.assertFalse(is_supported_chat_model("gemini", "gemini-4-hydrogen"))
        self.assertFalse(is_supported_chat_model("openrouter", "google/gemini-4-hydrogen:free"))


if __name__ == "__main__":
    unittest.main()

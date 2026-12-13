"""Ensure Gemini Hydrogen is hidden from normal chat but visible to coding free-tier discovery."""
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from providers import get_available_models


class GeminiHydrogenProviderTests(unittest.TestCase):
    @patch("providers.httpx.get")
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_hydrogen_is_hidden_by_default_and_explicitly_discoverable(self, enabled, key, get):
        response = Mock()
        response.json.return_value = {"models": [
            {"name": "models/gemini-4-hydrogen", "displayName": "Gemini 4 Hydrogen",
             "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1_048_576},
            {"name": "models/gemini-3.5-flash-lite", "displayName": "Gemini 3.5 Flash-Lite",
             "supportedGenerationMethods": ["generateContent"], "inputTokenLimit": 1_000_000},
        ]}
        get.return_value = response
        compatible_ids = {"gemini-4-hydrogen", "gemini-3.5-flash-lite"}

        class CompatibilityPage:
            def auto_paging_iter(self):
                return iter(SimpleNamespace(id=model_id) for model_id in compatible_ids)

        client = SimpleNamespace(models=SimpleNamespace(
            list=lambda: CompatibilityPage()
        ))
        with patch("providers.get_provider_client", return_value=client):
            ordinary = get_available_models("gemini", strict=True)
            coding = get_available_models("gemini", strict=True, include_hydrogen=True)
        self.assertNotIn("gemini-4-hydrogen", {model["id"] for model in ordinary})
        hydrogen = next(model for model in coding if model["id"] == "gemini-4-hydrogen")
        self.assertTrue(hydrogen["capabilities"]["tools"])
        self.assertEqual(hydrogen["context_length"], 1_048_576)


if __name__ == "__main__":
    unittest.main()

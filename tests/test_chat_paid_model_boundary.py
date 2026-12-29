import unittest
from unittest.mock import patch

from fastapi import HTTPException
import chat


class DeveloperOnlyModelBoundaryTests(unittest.TestCase):
    def test_ordinary_chat_rejects_hydrogen_before_provider_dispatch(self):
        request = chat.ChatRequest(
            conversation_id="conversation-1",
            message="Hello",
            provider="gemini",
            model="gemini-4-hydrogen",
        )
        with (
            patch.object(chat, "get_chat_conversation", return_value={"messages": []}),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "get_provider_client") as provider_client,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.chat(request)
        self.assertEqual(caught.exception.status_code, 403)
        provider_client.assert_not_called()

    def test_ordinary_chat_rejects_models_api_name_for_hydrogen(self):
        request = chat.ChatRequest(
            conversation_id="conversation-1",
            message="Hello",
            provider="gemini",
            model="models/gemini-4-hydrogen",
        )
        with (
            patch.object(chat, "get_chat_conversation", return_value={"messages": []}),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "get_provider_client") as provider_client,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.chat(request)
        self.assertEqual(caught.exception.status_code, 403)
        provider_client.assert_not_called()

    def test_ordinary_chat_rejects_openrouter_hydrogen_alias_before_dispatch(self):
        request = chat.ChatRequest(
            conversation_id="conversation-1",
            message="Hello",
            provider="openrouter",
            model="google/gemini-4-hydrogen",
        )
        with (
            patch.object(chat, "get_chat_conversation", return_value={"messages": []}),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "get_provider_client") as provider_client,
            patch.object(chat, "assess_intent_with_model") as intent_assessment,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.chat(request)
        self.assertEqual(caught.exception.status_code, 403)
        provider_client.assert_not_called()
        intent_assessment.assert_not_called()

    def test_ordinary_chat_rejects_namespaced_and_routed_hydrogen_alias(self):
        request = chat.ChatRequest(
            conversation_id="conversation-1",
            message="Hello",
            provider="openrouter",
            model="models/google/gemini-4-hydrogen:free",
        )
        with (
            patch.object(chat, "get_chat_conversation", return_value={"messages": []}),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "get_provider_client") as provider_client,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.chat(request)
        self.assertEqual(caught.exception.status_code, 403)
        provider_client.assert_not_called()

    def test_ordinary_chat_rejects_every_canonical_hydrogen_alias(self):
        cases = (
            ("gemini", "gemini-4-hydrogen"),
            ("gemini", "models/gemini-4-hydrogen"),
            ("openrouter", "google/gemini-4-hydrogen"),
            ("openrouter", "google/gemini-4-hydrogen:free"),
            ("openrouter", "models/google/gemini-4-hydrogen:free"),
        )
        for provider, model in cases:
            with self.subTest(provider=provider, model=model):
                request = chat.ChatRequest(
                    conversation_id="conversation-1", message="Hello",
                    provider=provider, model=model,
                )
                with (
                    patch.object(chat, "get_chat_conversation", return_value={"messages": []}),
                    patch.object(chat, "validate_images", return_value=[]),
                    patch.object(chat, "get_provider_client") as provider_client,
                ):
                    with self.assertRaises(HTTPException) as caught:
                        chat.chat(request)
                self.assertEqual(caught.exception.status_code, 403)
                provider_client.assert_not_called()

    def test_extension_assessment_rejects_openrouter_hydrogen_alias_before_tools(self):
        request = chat.ExtensionDecisionRequest(
            message="Find the right tool",
            provider="openrouter",
            model="google/gemini-4-hydrogen",
        )
        with (
            patch.object(chat, "get_all_tool_definitions") as definitions,
            patch.object(chat, "ai_decide_extensions") as assessment,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.decide_extensions(request)
        self.assertEqual(caught.exception.status_code, 403)
        definitions.assert_not_called()
        assessment.assert_not_called()

    def test_custom_default_hydrogen_is_rejected_before_snapshot_or_client_creation(self):
        request = chat.ExtensionDecisionRequest(
            message="Choose tools",
            provider="custom-test",
        )
        with (
            patch.object(chat, "is_custom_api_provider", return_value=True),
            patch.object(chat, "get_provider_model", return_value="models/gemini-4-hydrogen"),
            patch.object(chat, "get_custom_api_execution_snapshot") as snapshot,
            patch.object(chat, "get_all_tool_definitions") as definitions,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.decide_extensions(request)
        self.assertEqual(caught.exception.status_code, 403)
        snapshot.assert_not_called()
        definitions.assert_not_called()

    def test_custom_explicit_hydrogen_alias_is_rejected_before_snapshot(self):
        request = chat.ExtensionDecisionRequest(
            message="Choose tools",
            provider="custom-test",
            model="google/gemini-4-hydrogen:free",
        )
        with (
            patch.object(chat, "is_custom_api_provider", return_value=True),
            patch.object(chat, "get_provider_model", return_value="supported-default"),
            patch.object(chat, "get_custom_api_execution_snapshot") as snapshot,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.decide_extensions(request)
        self.assertEqual(caught.exception.status_code, 403)
        snapshot.assert_not_called()

    def test_custom_explicit_supported_model_overrides_hydrogen_default(self):
        request = chat.ExtensionDecisionRequest(
            message="Choose tools",
            provider="custom-test",
            model="supported-explicit-model",
        )
        snapshot_value = type("Snapshot", (), {
            "available": True,
            "selected_model": "supported-explicit-model",
        })()
        with (
            patch.object(chat, "is_custom_api_provider", return_value=True),
            patch.object(chat, "get_provider_model", return_value="gemini-4-hydrogen"),
            patch.object(
                chat, "get_custom_api_execution_snapshot", return_value=snapshot_value
            ) as snapshot,
            patch.object(chat, "guard_custom_api_client", return_value=object()),
            patch.object(chat, "get_all_tool_definitions", return_value=[]),
            patch.object(chat, "ai_decide_extensions", return_value={"ok": True}) as assess,
        ):
            result = chat.decide_extensions(request)
        snapshot.assert_called_once_with("custom-test", "supported-explicit-model")
        self.assertEqual(assess.call_args.args[2], "supported-explicit-model")
        self.assertEqual(result, {"ok": True})

    def test_extension_assessment_rejects_hydrogen_without_provider_call(self):
        request = chat.ExtensionDecisionRequest(
            message="Find the right tool",
            provider="gemini",
            model="gemini-4-hydrogen",
        )
        with (
            patch.object(chat, "get_all_tool_definitions") as definitions,
            patch.object(chat, "ai_decide_extensions") as assessment,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.decide_extensions(request)
        self.assertEqual(caught.exception.status_code, 403)
        definitions.assert_not_called()
        assessment.assert_not_called()


if __name__ == "__main__":
    unittest.main()

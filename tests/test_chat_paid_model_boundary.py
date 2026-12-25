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
            patch.object(chat, "get_conversation", return_value={"messages": []}),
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
            patch.object(chat, "get_conversation", return_value={"messages": []}),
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
            patch.object(chat, "get_conversation", return_value={"messages": []}),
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
            patch.object(chat, "get_conversation", return_value={"messages": []}),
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
                    patch.object(chat, "get_conversation", return_value={"messages": []}),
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


    def test_ordinary_chat_rejects_unlisted_paid_model_before_provider_dispatch(self):
        request = chat.ChatRequest(
            conversation_id="conversation-1", message="Hello",
            provider="openrouter", model="provider/paid-chat",
        )
        with (
            patch.object(chat, "get_conversation", return_value={"messages": []}),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "is_free_model", return_value=False),
            patch.object(chat, "get_provider_client") as provider_client,
        ):
            with self.assertRaises(HTTPException) as caught:
                chat.chat(request)
        self.assertEqual(caught.exception.status_code, 403)
        provider_client.assert_not_called()

    def test_extension_assessment_rejects_unlisted_paid_model(self):
        request = chat.ExtensionDecisionRequest(
            message="Choose tools", provider="openrouter", model="provider/paid-chat",
        )
        with (
            patch.object(chat, "is_free_model", return_value=False),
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

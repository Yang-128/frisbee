"""Regression coverage for clarification recovery review findings."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import chat
from intent_assessment import _is_single_pending_question, assess_intent


class NewTaskIsolationRegressionTests(unittest.TestCase):
    def test_new_task_phrasings_do_not_attach_to_pending_clarification(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        for message in (
            "Set a reminder to renew my passport.",
            "I'd like to book a flight to Paris.",
            "I would like to schedule a dentist appointment.",
            "Please translate this paragraph into French.",
            "Can you calculate my monthly payment?",
            "Please draft a cover letter.",
            "A flight to Paris, please.",
            "A hotel in Paris, please.",
            "A flight to Paris",
        ):
            with self.subTest(message=message):
                result = assess_intent(message, history)
                self.assertEqual(result["intent_type"], "direct")
                self.assertIsNone(result["clarification_context"])

    def test_imperative_format_instruction_answers_format_question(self):
        history = [
            {"role": "user", "content": "Prepare a response for my application."},
            {"role": "assistant", "content": "What format should I use?"},
        ]
        result = assess_intent("Please write it as a short memo.", history)
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(
            result["clarification_context"]["answers"],
            ["Please write it as a short memo."],
        )

    def test_imperative_format_instruction_is_new_task_for_unrelated_question(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent("Please write it as a short memo.", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_malformed_options_suffixes_are_not_pending_questions(self):
        for suffix in (
            "Options: /", "Options: One", "Options: One / ",
            "Options: One / One", "Options: One / Two / Three / Four / Five",
            "Options: " + ("x" * 181),
        ):
            with self.subTest(suffix=suffix):
                self.assertFalse(
                    _is_single_pending_question("Which format should I use?\n" + suffix)
                )

    def test_valid_serialized_options_remain_recoverable(self):
        self.assertTrue(
            _is_single_pending_question("Which format should I use?\nOptions: Memo / Email")
        )



    def test_unrelated_single_token_and_yes_no_do_not_attach_to_open_question(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        for message in ("Weather", "No", "Yes"):
            with self.subTest(message=message):
                result = assess_intent(message, history)
                self.assertEqual(result["intent_type"], "direct")
                self.assertIsNone(result["clarification_context"])

    def test_question_compatible_single_token_and_binary_answers_stay_deterministic(self):
        role_history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent("Internship.", role_history)
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(result["clarification_context"]["answers"], ["Internship."])

        language_history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "Which programming language should we focus on?"},
        ]
        result = assess_intent("Python.", language_history)
        self.assertEqual(result["intent_type"], "clarification_answer")

        binary_history = [
            {"role": "user", "content": "Prepare a draft."},
            {"role": "assistant", "content": "Would you like me to proceed?"},
        ]
        result = assess_intent("Yes", binary_history)
        self.assertEqual(result["intent_type"], "clarification_answer")

    def test_yes_no_does_not_answer_either_or_clarification(self):
        alternative_questions = (
            "Would you like a full revision or targeted suggestions?",
            "Do you prefer an email or a memo?",
            "Should I summarize this or rewrite it?",
        )
        for question in alternative_questions:
            history = [
                {"role": "user", "content": "Help me improve this document."},
                {"role": "assistant", "content": question},
            ]
            for answer in ("Yes", "No"):
                with self.subTest(question=question, answer=answer):
                    result = assess_intent(answer, history)
                    self.assertEqual(result["intent_type"], "direct")
                    self.assertIsNone(result["clarification_context"])

    def test_yes_no_remains_valid_for_polar_question(self):
        history = [
            {"role": "user", "content": "Prepare a draft."},
            {"role": "assistant", "content": "Would you like me to proceed?"},
        ]
        for answer in ("Yes", "No"):
            with self.subTest(answer=answer):
                result = assess_intent(answer, history)
                self.assertEqual(result["intent_type"], "clarification_answer")

    def test_yes_no_remains_valid_for_or_not_polar_constructions(self):
        polar_questions = (
            "Would you like me to proceed or not?",
            "Would you like me to proceed, or not?",
            "Should I continue or not?",
        )
        for question in polar_questions:
            history = [
                {"role": "user", "content": "Prepare a draft."},
                {"role": "assistant", "content": question},
            ]
            for answer in ("Yes", "No"):
                with self.subTest(question=question, answer=answer):
                    result = assess_intent(answer, history)
                    self.assertEqual(result["intent_type"], "clarification_answer")
                    self.assertEqual(
                        result["clarification_context"]["answers"], [answer]
                    )

    def test_yes_no_does_not_answer_nonterminal_or_not_alternatives(self):
        alternative_questions = (
            "Would you like a full revision or not a summary?",
            "Would you like me to proceed or not, or should I wait?",
        )
        for question in alternative_questions:
            history = [
                {"role": "user", "content": "Help me improve this document."},
                {"role": "assistant", "content": question},
            ]
            for answer in ("Yes", "No"):
                with self.subTest(question=question, answer=answer):
                    result = assess_intent(answer, history)
                    self.assertEqual(result["intent_type"], "direct")
                    self.assertIsNone(result["clarification_context"])

class DocumentRetryRegressionTests(unittest.TestCase):
    def test_unsaved_retry_document_is_attached_to_execution_history(self):
        document = {
            "path": "notes/reference.txt",
            "content": "Private reference text for this retry.",
        }
        conversation = {
            "id": "conversation-retry",
            "messages": [
                {
                    "id": 1,
                    "role": "user",
                    "content": "Summarize this document.",
                    "images": [],
                    "document": None,
                    "project_key": None,
                },
            ],
        }
        request = chat.ChatRequest(
            conversation_id="conversation-retry",
            message="Try again with this document.",
            provider="groq",
            model="selected-model",
            document_path="notes/reference.txt",
            retry_without_saving=True,
        )
        with (
            patch.object(
                chat, "get_latest_user_message",
                return_value={
                    "id": 1, "role": "user", "content": "Summarize this document.",
                    "images": [], "document": None, "project_key": None,
                },
            ),
            patch.object(chat, "get_conversation_for_retry", return_value=conversation) as get_conversation_for_retry,
            patch.object(
                chat,
                "reserve_retry_snapshot",
                return_value=SimpleNamespace(renew=lambda: True, release=lambda: None),
            ),
            patch.object(chat, "validate_images", return_value=[]),
            patch.object(chat, "get_provider_client", return_value=object()),
            patch.object(
                chat,
                "get_provider_model_capabilities",
                return_value={"available": True, "tools": True, "image": True},
            ),
            patch.object(chat, "save_message") as save,
            patch.object(chat, "start_execution"),
            patch.object(chat, "assess_intent") as deterministic,
            patch.object(chat, "assess_intent_with_model") as model_assessment,
            patch.object(
                chat, "_build_execution_messages",
                wraps=chat._build_execution_messages,
            ) as build,
            patch("app.read_document_content", return_value=document),
        ):
            response = chat.chat(request)

        self.assertEqual(response.media_type, "text/plain")
        save.assert_not_called()
        deterministic.assert_not_called()
        model_assessment.assert_not_called()
        execution_input = build.call_args.args[0]
        self.assertEqual(execution_input["messages"][0]["content"], "Try again with this document.")
        self.assertEqual(execution_input["messages"][0]["document"], document)
        get_conversation_for_retry.assert_called_once_with(
            "conversation-retry", 1, project_key=None
        )
        messages = chat._build_execution_messages(execution_input)
        self.assertIn("Private reference text for this retry.", messages[0]["content"])


if __name__ == "__main__":
    unittest.main()

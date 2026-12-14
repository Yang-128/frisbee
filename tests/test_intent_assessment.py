import json
import unittest
from types import SimpleNamespace

from intent_assessment import (
    assess_intent,
    assess_intent_with_model,
    should_skip_model_intent_assessment,
    _validated_options,
    _is_single_pending_question,
)


def completion(content, usage=None):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
        usage=usage,
    )


class FakeClient:
    def __init__(self, response):
        self.response = response
        self.calls = []
        self.chat = SimpleNamespace(
            completions=SimpleNamespace(create=self.create)
        )

    def with_options(self, **kwargs):
        self.options = kwargs
        return self

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self.response


class IntentRecoveryTests(unittest.TestCase):
    def test_greeting_skips_model_intent_assessment(self):
        for message in ("hi", "Hello!", "Good morning"):
            with self.subTest(message=message):
                self.assertTrue(
                    should_skip_model_intent_assessment(message, [])
                )

    def test_simple_general_knowledge_request_skips_model_assessment(self):
        self.assertTrue(
            should_skip_model_intent_assessment(
                "What is a prime number?", []
            )
        )
        self.assertTrue(
            should_skip_model_intent_assessment(
                "Define photosynthesis.", []
            )
        )

    def test_short_external_context_request_keeps_model_assessment(self):
        self.assertFalse(
            should_skip_model_intent_assessment(
                "What is my schedule today?", []
            )
        )

    def test_pending_clarification_answer_keeps_deterministic_recovery(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        self.assertFalse(
            should_skip_model_intent_assessment("Internship.", history)
        )

    def test_no_pending_question_proceeds_without_classifying_new_intent(self):
        history = [
            {"role": "user", "content": "What is 15% of 80?"},
            {"role": "assistant", "content": "12."},
        ]
        result = assess_intent("Thanks.", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_multiword_answer_falls_through_to_model_assessment(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent("Software engineering internship.", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_single_token_answer_fragment_recovers_original_request(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent("Internship.", history)
        context = result["clarification_context"]
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(context["original_request"], "Help me prepare for an interview.")
        self.assertEqual(context["clarification_question"], "What role is the interview for?")
        self.assertEqual(context["answers"], ["Internship."])
        self.assertEqual(context["answer"], "Internship.")
    def test_multiple_clarifications_preserve_all_prior_answers(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
            {"role": "user", "content": "Software engineering."},
            {"role": "assistant", "content": "What level is the position?"},
            {"role": "user", "content": "Internship."},
            {"role": "assistant", "content": "Which programming language should we focus on?"},
        ]
        result = assess_intent("Python.", history)
        context = result["clarification_context"]
        self.assertEqual(context["original_request"], "Help me prepare for an interview.")
        self.assertEqual(
            context["answers"],
            ["Software engineering.", "Internship.", "Python."],
        )
        self.assertEqual(
            context["clarification_questions"],
            [
                "What role is the interview for?",
                "What level is the position?",
                "Which programming language should we focus on?",
            ],
        )

    def test_options_bearing_question_recovers_answer(self):
        history = [
            {"role": "user", "content": "Correct my essay."},
            {
                "role": "assistant",
                "content": "Would you like a full revision or targeted suggestions?\n"
                           "Options: Full revision / Targeted suggestions",
            },
        ]
        result = assess_intent("Targeted suggestions", history)
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(
            result["clarification_context"]["original_request"],
            "Correct my essay.",
        )
        self.assertEqual(
            result["clarification_context"]["clarification_question"],
            "Would you like a full revision or targeted suggestions?",
        )
        self.assertEqual(
            result["clarification_context"]["answers"],
            ["Targeted suggestions"],
        )

    def test_new_imperative_requests_are_not_attached_to_pending_context(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        for message in (
            "Book a flight to Paris.",
            "Schedule a dentist appointment.",
            "Translate this paragraph into French.",
            "Calculate the monthly payment.",
            "Find a nearby pharmacy.",
            "Remind me to call Sam tomorrow.",
            "Need to book a flight to Paris.",
            "I'd love to book a flight to Paris.",
            "Arrange a taxi for tomorrow.",
            "A flight to Paris, please.",
            "A hotel in Paris, please.",
            "A flight to Paris",
        ):
            with self.subTest(message=message):
                result = assess_intent(message, history)
                self.assertEqual(result["intent_type"], "direct")
                self.assertIsNone(result["clarification_context"])

    def test_unrecognized_long_declarative_request_is_not_attached(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent(
            "I am looking for a new apartment in Vancouver.", history
        )
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_new_question_is_not_attached_to_pending_context(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        result = assess_intent("What is the capital of France?", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_cancellation_is_not_attached_to_pending_context(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        for message in (
            "Never mind.", "Cancel that", "Forget it",
            "Stop working on that.", "I don't need this anymore.",
            "I no longer need that.", "Drop this.",
        ):
            with self.subTest(message=message):
                result = assess_intent(message, history)
                self.assertEqual(result["intent_type"], "direct")
                self.assertIsNone(result["clarification_context"])

    def test_long_or_multi_question_assistant_message_is_not_pending(self):
        history = [
            {"role": "user", "content": "Help me prepare."},
            {
                "role": "assistant",
                "content": "I can help with that. What role is it for? What level?",
            },
        ]
        result = assess_intent("Software engineering.", history)
        self.assertIsNone(result["clarification_context"])

    def test_memo_format_answer_does_not_match_unrelated_report_question(self):
        history = [
            {"role": "user", "content": "Help me identify the document."},
            {"role": "assistant", "content": "Which report are you referring to?"},
        ]
        result = assess_intent("Please write it as a short memo.", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_broader_cancellation_phrases_do_not_continue_pending_task(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        for message in ("Stop working on that.", "I don't need this anymore."):
            with self.subTest(message=message):
                result = assess_intent(message, history)
                self.assertEqual(result["intent_type"], "direct")
                self.assertIsNone(result["clarification_context"])

    def test_generic_assistant_closing_question_is_not_pending(self):
        history = [
            {"role": "user", "content": "What is 15% of 80?"},
            {"role": "assistant", "content": "Anything else?"},
        ]
        result = assess_intent("No, thanks.", history)
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_non_assistant_latest_message_is_not_pending(self):
        history = [
            {"role": "user", "content": "Help me prepare."},
            {"role": "assistant", "content": "What role is it for?"},
            {"role": "user", "content": "Software engineering."},
        ]
        result = assess_intent("Internship.", history)
        self.assertIsNone(result["clarification_context"])


class ModelAssessmentTests(unittest.TestCase):
    def test_proceed_uses_selected_model_once_without_tools_or_streaming(self):
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"high"}',
            SimpleNamespace(prompt_tokens=12, completion_tokens=3),
        ))
        result = assess_intent_with_model(
            "What is 2 + 2?", [], client, "selected-model"
        )
        self.assertFalse(result["needs_clarification"])
        self.assertEqual(result["_usage"], {"input_tokens": 12, "output_tokens": 3})
        self.assertEqual(client.options, {"timeout": 4.0, "max_retries": 0})
        self.assertEqual(len(client.calls), 1)
        call = client.calls[0]
        self.assertEqual(call["model"], "selected-model")
        self.assertEqual(call["temperature"], 0)
        self.assertEqual(call["max_tokens"], 220)
        self.assertNotIn("tools", call)
        self.assertNotIn("stream", call)

    def test_openrouter_assessment_uses_nested_reasoning_effort_shape(self):
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"high"}'
        ))
        assess_intent_with_model(
            "Please classify this request.", [],
            client, "provider/reasoning-chat",
            reasoning_kwargs={"reasoning": {"effort": "low"}},
        )
        self.assertEqual(
            client.calls[0]["reasoning"],
            {"effort": "low"},
        )
        self.assertNotIn("reasoning_effort", client.calls[0])

    def test_meta_assessment_uses_top_level_reasoning_effort(self):
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"high"}'
        ))
        assess_intent_with_model(
            "Please classify this request.", [],
            client, "muse-ember-1.1",
            reasoning_kwargs={"reasoning_effort": "low"},
        )
        self.assertEqual(client.calls[0]["reasoning_effort"], "low")
        self.assertNotIn("reasoning", client.calls[0])

    def test_invalid_reasoning_kwargs_are_not_forwarded(self):
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"high"}'
        ))
        assess_intent_with_model(
            "Please classify this request.", [],
            client, "selected-model",
            reasoning_kwargs={"reasoning_effort": "unsupported"},
        )
        self.assertNotIn("reasoning_effort", client.calls[0])
        self.assertNotIn("reasoning", client.calls[0])

    def test_clarification_has_one_question_and_bounded_options(self):
        client = FakeClient(completion(
            json.dumps({
                "decision": "clarify",
                "confidence": "high",
                "question": "Would you like a full revision or targeted suggestions?",
                "options": ["Full revision", "Targeted suggestions"],
            })
        ))
        result = assess_intent_with_model(
            "Correct my essay.", [], client, "selected-model"
        )
        self.assertTrue(result["needs_clarification"])
        self.assertEqual(result["intent_type"], "semantic_clarification")
        self.assertEqual(result["question"], "Would you like a full revision or targeted suggestions?")
        self.assertEqual(result["options"], ["Full revision", "Targeted suggestions"])
        self.assertIsNone(result["clarification_context"])

    def test_missing_usage_metadata_does_not_fail_assessment(self):
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"medium"}'
        ))
        result = assess_intent_with_model(
            "Summarize this.", [], client, "selected-model"
        )
        self.assertFalse(result["needs_clarification"])
        self.assertNotIn("_usage", result)

    def test_malformed_optional_usage_is_best_effort(self):
        client = FakeClient(completion(
            '{"decision":"clarify","confidence":"high",'
            '"question":"Which section should I focus on?"}',
            SimpleNamespace(prompt_tokens="not-a-number", completion_tokens=-4),
        ))
        result = assess_intent_with_model(
            "Correct my essay.", [], client, "selected-model"
        )
        self.assertTrue(result["needs_clarification"])
        self.assertEqual(result["_usage"], {"input_tokens": 0, "output_tokens": 0})

    def test_options_require_two_to_four_distinct_serializable_choices(self):
        self.assertEqual(_validated_options(["Memo", "Email"]), ["Memo", "Email"])
        for options in (
            ["Memo"],
            ["Memo", "Memo"],
            ["Memo / Email", "Report"],
            ["One", "Two", "Three", "Four", "Five"],
        ):
            with self.subTest(options=options):
                with self.assertRaises(ValueError):
                    _validated_options(options)

    def test_options_validator_enforces_exact_persisted_aggregate_boundary(self):
        exactly_180 = ["A" * 40, "B" * 40, "C" * 40, "D" * 42]
        serialized_180 = "Options: " + " / ".join(exactly_180)
        self.assertEqual(len(serialized_180), 180)
        self.assertEqual(_validated_options(exactly_180), exactly_180)
        self.assertTrue(_is_single_pending_question(
            "Which approach should I use?\n" + serialized_180
        ))

        exactly_181 = ["A" * 40, "B" * 40, "C" * 40, "D" * 43]
        serialized_181 = "Options: " + " / ".join(exactly_181)
        self.assertEqual(len(serialized_181), 181)
        with self.assertRaises(ValueError):
            _validated_options(exactly_181)
        self.assertFalse(_is_single_pending_question(
            "Which approach should I use?\n" + serialized_181
        ))

    def test_model_can_confirm_pending_clarification_answer(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
        ]
        client = FakeClient(completion(
            '{"decision":"answer","confidence":"high"}'
        ))
        result = assess_intent_with_model(
            "Software engineering internship.", history, client, "selected-model"
        )
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(
            result["clarification_context"]["answers"],
            ["Software engineering internship."],
        )

    def test_model_rejects_memo_instruction_as_answer_to_report_identity_question(self):
        history = [
            {"role": "user", "content": "Help me identify the document."},
            {"role": "assistant", "content": "Which report are you referring to?"},
        ]
        client = FakeClient(completion(
            '{"decision":"proceed","confidence":"high"}'
        ))
        result = assess_intent_with_model(
            "Please write it as a short memo.", history, client, "selected-model"
        )
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_model_confirmed_answer_preserves_accumulated_clarification_answers(self):
        history = [
            {"role": "user", "content": "Help me prepare for an interview."},
            {"role": "assistant", "content": "What role is the interview for?"},
            {"role": "user", "content": "Software engineering."},
            {"role": "assistant", "content": "What level is the position?"},
            {"role": "user", "content": "Internship."},
            {"role": "assistant", "content": "Which programming language should we focus on?"},
        ]
        client = FakeClient(completion(
            '{"decision":"answer","confidence":"high"}'
        ))
        result = assess_intent_with_model(
            "Python.", history, client, "selected-model"
        )
        self.assertEqual(result["intent_type"], "clarification_answer")
        self.assertEqual(
            result["clarification_context"]["answers"],
            ["Software engineering.", "Internship.", "Python."],
        )
        self.assertEqual(
            result["clarification_context"]["clarification_questions"],
            [
                "What role is the interview for?",
                "What level is the position?",
                "Which programming language should we focus on?",
            ],
        )

    def test_model_answer_decision_without_pending_question_proceeds(self):
        client = FakeClient(completion(
            '{"decision":"answer","confidence":"high"}'
        ))
        result = assess_intent_with_model(
            "Software engineering internship.", [], client, "selected-model"
        )
        self.assertEqual(result["intent_type"], "direct")
        self.assertIsNone(result["clarification_context"])

    def test_low_confidence_clarification_proceeds(self):
        client = FakeClient(completion(
            '{"decision":"clarify","confidence":"low","question":"Which one?"}'
        ))
        result = assess_intent_with_model(
            "Do the task.", [], client, "selected-model"
        )
        self.assertFalse(result["needs_clarification"])

    def test_malformed_response_raises_for_caller_fail_open_boundary(self):
        client = FakeClient(completion("not json"))
        with self.assertRaises(ValueError):
            assess_intent_with_model("Do the task.", [], client, "selected-model")

    def test_invalid_multiple_questions_are_rejected(self):
        client = FakeClient(completion(
            json.dumps({
                "decision": "clarify",
                "confidence": "high",
                "question": "Which file should I review? What format?",
            })
        ))
        with self.assertRaises(ValueError):
            assess_intent_with_model("Review this.", [], client, "selected-model")


    def test_model_assessment_returns_concise_conversation_title(self):
        client = FakeClient(completion(json.dumps({
            "decision": "proceed",
            "confidence": "high",
            "title": "Plan a weekly study routine",
        })))
        result = assess_intent_with_model(
            "Help me plan my week.", [], client, "selected-model"
        )
        self.assertEqual(result["title"], "Plan a weekly study routine")

    def test_invalid_model_title_is_ignored_without_failing_assessment(self):
        client = FakeClient(completion(json.dumps({
            "decision": "proceed",
            "confidence": "high",
            "title": "x" * 65,
        })))
        result = assess_intent_with_model(
            "Help me plan my week.", [], client, "selected-model"
        )
        self.assertNotIn("title", result)

if __name__ == "__main__":
    unittest.main()

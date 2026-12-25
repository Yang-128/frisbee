"""Focused offline tests for the Gemini Free Tier developer adapter."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx

from gemini_hydrogen_free import (
    GEMINI_MODELS,
    MODEL_ID,
    GeminiHydrogenFreeAdapter,
    HydrogenFreeTierError,
    assert_safe_history,
    assert_safe_snapshot,
    assert_safe_text,
    interaction_cursor_is_fresh,
    safe_tool_result,
    verify_free_tier_model,
)


API_KEY = "fixture-gemini-api-key"
VERIFIED = True
TOOLS = [{
    "type": "function",
    "function": {
        "name": "coding_search",
        "description": "Search the approved public source snapshot.",
        "parameters": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}]


class Response:
    def __init__(self, payload):
        self.payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self.payload


def model_get(models=None, *, pages=None):
    calls = []
    page_results = list(pages or [{
        "models": models if models is not None else [{
            "name": "models/gemini-4-hydrogen-001",
            "baseModelId": MODEL_ID,
            "supportedGenerationMethods": ["generateContent"],
        }]
    }])

    def get(url, *, params=None, headers=None, **kwargs):
        calls.append((url, params, headers, kwargs))
        if url != GEMINI_MODELS:
            raise AssertionError("Only the Gemini model-list API is expected.")
        if headers != {"x-goog-api-key": API_KEY}:
            raise AssertionError("The API key must be sent only in the model-list header.")
        return Response(page_results.pop(0))

    return get, calls


def completed_interaction(identifier, *, status="completed", steps=None,
                          input_tokens=12, output_tokens=5, output_text="",
                          continuation_token=None, created=None):
    return SimpleNamespace(
        id=identifier,
        status=status,
        created=created or datetime.now(timezone.utc).isoformat(),
        steps=steps or [],
        output_text=output_text,
        continuation_token=continuation_token,
        usage=SimpleNamespace(
            total_input_tokens=input_tokens,
            total_output_tokens=output_tokens,
        ),
    )


def stream_event(interaction):
    return SimpleNamespace(event_type="interaction.completed", interaction=interaction)


def interaction_created(interaction_id, created=None):
    return SimpleNamespace(
        event_type="interaction.created",
        interaction=SimpleNamespace(id=interaction_id, created=created),
    )


def status_update(interaction_id, status="in_progress", continuation_token=None,
                  event_id=None, usage=None):
    return SimpleNamespace(
        event_type="interaction.status_update",
        interaction_id=interaction_id,
        status=status,
        continuation_token=continuation_token,
        event_id=event_id,
        usage=usage,
    )


def text_delta(value):
    return SimpleNamespace(
        event_type="step.delta",
        step_id="text-step",
        delta=SimpleNamespace(type="text", text=value),
    )


def adapter_for(client, *, previous_interaction_id=None, continuation_token=None,
                previous_interaction_created_at=None, public_source_verifier=None,
                pace=None, dispatch_gate=None):
    return GeminiHydrogenFreeAdapter(
        API_KEY,
        client=client,
        verifier=lambda _key: VERIFIED,
        initial_verification=VERIFIED,
        previous_interaction_id=previous_interaction_id,
        continuation_token=continuation_token,
        previous_interaction_created_at=previous_interaction_created_at,
        pace=pace or (lambda _seconds: None),
        dispatch_gate=dispatch_gate or (lambda _key, **_kwargs: None),
        public_source_verifier=public_source_verifier or (lambda: True),
    )


class GeminiHydrogenFreeTierTests(unittest.TestCase):
    def test_model_visibility_uses_only_the_gemini_model_list_api(self):
        get, calls = model_get()
        result = verify_free_tier_model(API_KEY, http_get=get)

        self.assertIs(result, True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], GEMINI_MODELS)
        self.assertNotIn(API_KEY, str(result))

    def test_model_visibility_supports_pagination_without_cloud_admin_apis(self):
        get, calls = model_get(pages=[
            {"models": [], "nextPageToken": "next-page"},
            {"models": [{
                "name": "models/gemini-4-hydrogen-001",
                "baseModelId": MODEL_ID,
                "supportedGenerationMethods": ["generateContent"],
            }]},
        ])
        result = verify_free_tier_model(API_KEY, http_get=get)

        self.assertIs(result, True)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][1]["pageToken"], "next-page")

    def test_model_visibility_rejects_missing_model_or_missing_generation_method(self):
        cases = (
            [],
            [{"name": "models/gemini-4-hydrogen-001",
              "baseModelId": MODEL_ID, "supportedGenerationMethods": ["countTokens"]}],
            [{"name": "models/gemini-4-hydrogen-001",
              "supportedGenerationMethods": ["generateContent"]}],
        )
        for models in cases:
            with self.subTest(models=models):
                get, _ = model_get(models)
                with self.assertRaises(HydrogenFreeTierError):
                    verify_free_tier_model(API_KEY, http_get=get)

    def test_model_visibility_rejects_invalid_key_and_malformed_response(self):
        with self.assertRaises(HydrogenFreeTierError):
            verify_free_tier_model(" ", http_get=Mock())

        get = Mock(return_value=Response({"models": "not-a-list"}))
        with self.assertRaises(HydrogenFreeTierError):
            verify_free_tier_model(API_KEY, http_get=get)

    def test_secret_and_private_key_content_is_rejected(self):
        unsafe = (
            "GEMINI_API_KEY=AIzaSyB123456789012345678901234567890",
            "AWS_SECRET_ACCESS_KEY=very-secret-value",
            "-----BEGIN PRIVATE KEY-----\n" + "A" * 80 + "\n-----END PRIVATE KEY-----",
            "-----BEGIN PGP PRIVATE KEY BLOCK-----\n" + "A" * 80 + "\n",
            "password: correct-horse-battery-staple",
        )
        for value in unsafe:
            with self.subTest(value=value[:30]):
                with self.assertRaises(HydrogenFreeTierError):
                    assert_safe_text(value, label="fixture")

    def test_personal_information_is_rejected(self):
        for value in (
            "Contact student@school.ca",
            "Call me at 250-555-1234",
            "SSN 987-65-4321",
            "Card 4012 8888 8888 1881",
        ):
            with self.subTest(value=value):
                with self.assertRaises(HydrogenFreeTierError):
                    assert_safe_text(value, label="issue text")

    def test_public_source_snapshot_rejects_sensitive_paths_and_contents(self):
        safe = {
            "app.py": "def main():\n    return 'public fixture'\n",
            "tests/test_sample.py": "def test_sample():\n    assert True\n",
        }
        self.assertEqual(assert_safe_snapshot(safe), safe)
        for path, text in (
            (".env", "SAFE_FOR_TEST=fixture"),
            ("config/credentials.yaml", "name: test"),
            ("keys/service-account.json", "{}"),
            ("private/id_rsa", "fixture"),
            ("settings.yaml", "api_key: actual-secret-value"),
        ):
            with self.subTest(path=path):
                with self.assertRaises(HydrogenFreeTierError):
                    assert_safe_snapshot({path: text})

    def test_cursor_freshness_uses_twenty_hour_local_safety_window(self):
        now = datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc)
        cases = (
            (timedelta(hours=19, minutes=59, seconds=59), True),
            (timedelta(hours=20), False),
            (timedelta(hours=20, seconds=1), False),
            (timedelta(days=1), False),
            (-timedelta(seconds=1), False),
        )
        for age, expected in cases:
            created = (now - age).isoformat()
            with self.subTest(age=age):
                self.assertEqual(interaction_cursor_is_fresh(created, now=now), expected)

    def test_history_screens_content_and_discards_an_incomplete_cursor_as_a_unit(self):
        fresh = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
        history = [{
            "summary": "Safe checkpoint",
            "provider_interaction_id": "opaque-interaction",
            "provider_interaction_created_at": fresh,
            "provider_continuation_token": "cursor-token",
            "provider_continuation_pending": True,
        }, {
            "summary": "Malformed cursor is discarded",
            "provider_interaction_id": "bad-cursor",
            "provider_continuation_pending": True,
            "unrelated": "retained",
        }]
        assert_safe_history(history)
        self.assertEqual(history[0]["provider_continuation_token"], "cursor-token")
        self.assertNotIn("provider_interaction_id", history[1])
        self.assertEqual(history[1]["unrelated"], "retained")

    def test_history_rejects_secret_bearing_tool_output(self):
        history = [{
            "summary": "Public fixture",
            "recent_actions": [{
                "operation": "run_command",
                "result": "AWS_SECRET_ACCESS_KEY=actual-secret-value",
            }],
            "provider_interaction_id": "opaque-interaction",
            "provider_interaction_created_at": datetime.now(timezone.utc).isoformat(),
            "provider_continuation_token": "cursor-token",
            "provider_continuation_pending": True,
        }]
        with self.assertRaises(HydrogenFreeTierError):
            assert_safe_history(history)

    def test_streaming_uses_declared_client_function_tools_and_provider_usage(self):
        interaction = completed_interaction(
            "interaction-one",
            steps=[{
                "type": "function_call",
                "name": "coding_search",
                "id": "call-one",
                "arguments": {"query": "find the parser"},
            }],
            input_tokens=18,
            output_tokens=7,
            output_text="Inspect the parser.",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[text_delta("Inspect "), stream_event(interaction)])
        ))
        adapter = adapter_for(sdk)
        result = adapter.create(MODEL_ID, [
            {"role": "system", "content": "Use the tools."},
            {"role": "user", "content": "Inspect the public fixture."},
        ], TOOLS)

        message = result.choices[0].message
        self.assertEqual(message.content, "Inspect ")
        self.assertEqual(message.tool_calls[0].function.name, "coding_search")
        self.assertEqual(result.usage.prompt_tokens, 18)
        self.assertEqual(result.usage.completion_tokens, 7)
        sdk.interactions.create.assert_called_once()
        self.assertEqual(sdk.interactions.create.call_args.kwargs["store"], True)
        self.assertEqual(sdk.interactions.create.call_args.kwargs["automatic_continuation"], False)

    def test_function_result_continues_the_same_interaction(self):
        call_interaction = completed_interaction(
            "interaction-one",
            status="requires_action",
            steps=[{
                "type": "function_call",
                "name": "coding_search",
                "id": "call-one",
                "arguments": {"query": "find the parser"},
            }],
        )
        final_interaction = completed_interaction(
            "interaction-two",
            output_text="The parser is in app.py.",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(
            side_effect=[[stream_event(call_interaction)], [stream_event(final_interaction)]]
        )))
        adapter = adapter_for(sdk)
        messages = [
            {"role": "system", "content": "Use declared tools."},
            {"role": "user", "content": "Find the parser."},
        ]
        first = adapter.create(MODEL_ID, messages, TOOLS)
        messages.append(first.choices[0].message.model_dump())
        messages.append({
            "role": "tool", "tool_call_id": "call-one",
            "content": safe_tool_result({"matches": ["app.py"]}),
        })
        second = adapter.create(MODEL_ID, messages, TOOLS)

        self.assertIn("The parser is", second.choices[0].message.content)
        self.assertEqual(sdk.interactions.create.call_count, 2)
        self.assertEqual(
            sdk.interactions.create.call_args_list[1].kwargs["previous_interaction_id"],
            "interaction-one",
        )

    def test_decode_continuation_is_paced_once_per_minute_and_reuses_valid_cursor(self):
        now = datetime.now(timezone.utc)
        created = (now - timedelta(minutes=1)).isoformat()
        hop_one = completed_interaction(
            "interaction-one", status="requires_continuation",
            continuation_token="cursor-one",
        )
        hop_two = completed_interaction("interaction-two", output_text="Done.")
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(
            side_effect=[[stream_event(hop_one)], [stream_event(hop_two)]]
        )))
        pace = Mock()
        adapter = adapter_for(sdk, pace=pace)

        result = adapter.create(MODEL_ID, [
            {"role": "system", "content": "Continue safely."},
            {"role": "user", "content": "Inspect the fixture."},
        ], TOOLS)

        self.assertEqual(result.choices[0].message.content, "Done.")
        pace.assert_called_once_with(60.0)
        self.assertEqual(sdk.interactions.create.call_count, 2)
        self.assertEqual(
            sdk.interactions.create.call_args_list[1].kwargs["continuation_token"],
            "cursor-one",
        )

    def test_public_source_is_revalidated_before_each_continuation_hop(self):
        hop_one = completed_interaction(
            "interaction-one", status="requires_continuation",
            continuation_token="cursor-one",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(
            side_effect=[[stream_event(hop_one)], [stream_event(
                completed_interaction("interaction-two", output_text="Done.")
            )]]
        )))
        calls = []
        adapter = adapter_for(
            sdk, public_source_verifier=lambda: calls.append("verified") or True,
        )
        adapter.create(MODEL_ID, [
            {"role": "system", "content": "System."},
            {"role": "user", "content": "Review public source."},
        ], TOOLS)
        self.assertEqual(calls, ["verified", "verified"])

    def test_revoked_public_source_stops_before_provider_dispatch(self):
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock()))
        adapter = adapter_for(sdk, public_source_verifier=lambda: False)
        with self.assertRaises(HydrogenFreeTierError):
            adapter.create(MODEL_ID, [
                {"role": "system", "content": "System."},
                {"role": "user", "content": "Inspect the source."},
            ], TOOLS)
        sdk.interactions.create.assert_not_called()

    def test_provider_429_is_not_retried_or_fallen_back(self):
        event = SimpleNamespace(
            event_type="error",
            error=SimpleNamespace(code=429, message="quota exhausted"),
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[event])
        ))
        adapter = adapter_for(sdk)
        with self.assertRaises(HydrogenFreeTierError) as caught:
            adapter.create(MODEL_ID, [
                {"role": "system", "content": "System."},
                {"role": "user", "content": "Try once."},
            ], TOOLS)
        self.assertEqual(caught.exception.status_code, 429)
        sdk.interactions.create.assert_called_once()

    def test_adapter_rejects_wrong_model_and_unsupported_generation_options(self):
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock()))
        adapter = adapter_for(sdk)
        messages = [
            {"role": "system", "content": "System."},
            {"role": "user", "content": "Inspect."},
        ]
        with self.assertRaises(HydrogenFreeTierError):
            adapter.create("another-model", messages, TOOLS)
        with self.assertRaises(HydrogenFreeTierError):
            adapter.create(MODEL_ID, messages, TOOLS, temperature=0.5)
        sdk.interactions.create.assert_not_called()


if __name__ == "__main__":
    unittest.main()

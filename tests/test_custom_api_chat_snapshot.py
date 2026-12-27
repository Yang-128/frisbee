import asyncio
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import chat
import custom_api_connections as custom
import providers


class CustomAPIChatSnapshotDispatchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config_patcher = patch.object(
            custom, "CONFIG_PATH", Path(self.directory.name) / "custom.json"
        )
        self.config_patcher.start()
        self.addCleanup(self.config_patcher.stop)
        self.keys_patcher = patch.dict(providers.SESSION_PROVIDER_KEYS, {}, clear=True)
        self.keys_patcher.start()
        self.addCleanup(self.keys_patcher.stop)
        self.validation_patcher = patch.dict(
            providers.SESSION_PROVIDER_VALIDATION, {}, clear=True
        )
        self.validation_patcher.start()
        self.addCleanup(self.validation_patcher.stop)
        self.saved_patcher = patch("providers.read_saved_credential", return_value=None)
        self.saved_patcher.start()
        self.addCleanup(self.saved_patcher.stop)

    @staticmethod
    def payload(**overrides):
        value = {
            "name": "Chat Snapshot Gateway",
            "base_url": "https://old-api.example.com/v1",
            "model_ids": ["model-a"],
            "default_model": "model-a",
            "supports_tools": True,
            "supports_image": True,
            "enabled": True,
        }
        value.update(overrides)
        return value

    def _assert_stale_profile_blocks_actual_intent_dispatch(self, mutation, *, images=False):
        record = custom.create_custom_api_connection(self.payload())
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        assessment_started = threading.Event()
        mutation_completed = threading.Event()
        mutation_errors = []
        api_requests = []
        constructed_clients = []

        class FakeClient:
            def __init__(self, endpoint, credential):
                self.endpoint = endpoint
                self.credential = credential
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(
                        create=self.create,
                        with_raw_response=SimpleNamespace(create=self.create),
                    )
                )

            def with_options(self, **_options):
                return self

            def create(self, **arguments):
                api_requests.append({
                    "endpoint": self.endpoint,
                    "credential": self.credential,
                    "arguments": arguments,
                })
                return SimpleNamespace(choices=[])

        def make_client(endpoint, credential):
            client = FakeClient(endpoint, credential)
            constructed_clients.append(client)
            return client

        def mutate_concurrently():
            try:
                if not assessment_started.wait(5):
                    raise AssertionError("intent assessment did not reach its barrier")
                mutation(connection_id)
            except BaseException as error:
                mutation_errors.append(error)
            finally:
                mutation_completed.set()

        mutator = threading.Thread(target=mutate_concurrently, daemon=True)
        mutator.start()

        def assessment(_message, _history, client, model, **_kwargs):
            assessment_started.set()
            if not mutation_completed.wait(5):
                raise AssertionError("profile mutation did not complete during assessment")
            # This is the exact SDK call shape used by assess_intent_with_model.
            # The guarded wrapper must reject it before the underlying client
            # reaches the obsolete endpoint.
            return client.with_options(timeout=4.0, max_retries=0).chat.completions.create(
                model=model,
                messages=[{"role": "user", "content": "assessment"}],
                max_tokens=220,
            )

        request = chat.ChatRequest(
            conversation_id="snapshot-conversation",
            message="Describe this image." if images else "Check the request.",
            provider=connection_id,
            model="model-a",
            images=["test-image"] if images else [],
        )
        conversation = {"id": "snapshot-conversation", "messages": []}

        try:
            with (
                patch.object(providers, "_custom_api_client_from_snapshot", side_effect=make_client),
                patch.object(chat, "get_conversation", return_value=conversation),
                patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
                patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
                patch.object(chat, "get_all_tool_definitions", return_value=[]),
                patch.object(chat, "select_initial_tools", return_value=([], "full")),
                patch.object(chat, "execute_tool", return_value="LOCAL_TIME"),
                patch.object(chat, "save_provider_headers"),
                patch.object(chat, "append_execution_event", return_value=1),
                patch.object(chat, "start_execution"),
                patch.object(chat, "save_message"),
                patch.object(chat, "record_provider_request"),
                patch.object(chat, "record_usage"),
                patch.object(chat, "record_turn_usage"),
                patch.object(chat, "assess_intent", return_value={
                    "needs_clarification": False,
                    "intent_type": "direct",
                    "clarification_context": None,
                }),
                patch.object(chat, "assess_intent_with_model", side_effect=assessment),
            ):
                with self.assertRaises(Exception) as raised:
                    chat.chat(request)
        finally:
            mutator.join(timeout=5)

        self.assertFalse(mutator.is_alive(), "mutation thread did not finish")
        self.assertEqual(mutation_errors, [])
        self.assertEqual(len(constructed_clients), 1)
        self.assertEqual(constructed_clients[0].endpoint, "https://old-api.example.com/v1")
        self.assertEqual(constructed_clients[0].credential, "credential-v1")
        self.assertEqual(
            api_requests,
            [],
            "an SDK request reached a profile endpoint after the snapshot became stale",
        )
        # Staleness must be distinguished from ordinary advisory assessment
        # failures, which intentionally fail open.
        from fastapi import HTTPException
        self.assertIsInstance(raised.exception, HTTPException)
        self.assertEqual(raised.exception.status_code, 409)

    def test_credential_change_during_intent_assessment_blocks_provider_dispatch(self):
        def rotate_credential(connection_id):
            with custom.LOCK:
                providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v2"
                custom.PROFILE_GENERATIONS[connection_id] += 1
        self._assert_stale_profile_blocks_actual_intent_dispatch(rotate_credential)

    def test_image_capability_revoked_during_intent_assessment_blocks_dispatch(self):
        def revoke_image(connection_id):
            custom.update_custom_api_connection(
                connection_id, self.payload(supports_image=False)
            )
        self._assert_stale_profile_blocks_actual_intent_dispatch(
            revoke_image, images=True
        )

    def test_tool_capability_changed_during_intent_assessment_blocks_dispatch(self):
        def revoke_tools(connection_id):
            custom.update_custom_api_connection(
                connection_id, self.payload(supports_tools=False)
            )
        self._assert_stale_profile_blocks_actual_intent_dispatch(revoke_tools)

    def test_profile_deletion_during_intent_assessment_blocks_dispatch(self):
        def delete_profile(connection_id):
            self.assertTrue(custom.delete_custom_api_connection(connection_id))
        self._assert_stale_profile_blocks_actual_intent_dispatch(delete_profile)

    def test_endpoint_replacement_and_reconnection_never_dispatch_to_old_endpoint(self):
        def replace_and_reconnect(connection_id):
            with custom.LOCK:
                custom.update_custom_api_connection(
                    connection_id,
                    self.payload(base_url="https://new-api.example.net/v2"),
                )
                providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v2"
                providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        self._assert_stale_profile_blocks_actual_intent_dispatch(replace_and_reconnect)

    def _run_custom_profile_tool_response(self, *, supports_tools, revoke_before_execution=False):
        record = custom.create_custom_api_connection(
            self.payload(supports_tools=supports_tools, supports_image=False)
        )
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        tool = {
            "type": "function",
            "function": {
                "name": "lookup_test",
                "description": "Test-only lookup",
                "parameters": {"type": "object", "properties": {}},
            },
        }
        tool_call = SimpleNamespace(
            id="tool-call-1",
            function=SimpleNamespace(name="lookup_test", arguments="{}"),
        )
        assistant_message = SimpleNamespace(
            content=None,
            tool_calls=[tool_call],
            model_dump=lambda exclude_none: {
                "role": "assistant",
                "tool_calls": [{
                    "id": "tool-call-1",
                    "type": "function",
                    "function": {"name": "lookup_test", "arguments": "{}"},
                }],
            },
        )
        completion = SimpleNamespace(
            usage=None,
            choices=[SimpleNamespace(message=assistant_message)],
        )
        captured_requests = []

        class FakeClient:
            def __init__(self, endpoint, credential):
                self.endpoint = endpoint
                self.credential = credential
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(
                        with_raw_response=SimpleNamespace(create=self.create)
                    )
                )

            def with_options(self, **_options):
                return self

            def create(self, **arguments):
                captured_requests.append(arguments)
                return SimpleNamespace(headers={}, parse=lambda: completion)

        def append_event(_run_id, kind, _status, step_id=None, detail=None):
            if (
                revoke_before_execution
                and kind == "tool_start"
                and step_id == "tool-call-1"
            ):
                custom.update_custom_api_connection(
                    connection_id,
                    self.payload(supports_tools=False, supports_image=False),
                )
            return 1

        execute_chat_tool = Mock(return_value="unexpected execution")
        request = chat.ChatRequest(
            conversation_id="snapshot-tool-conversation",
            message="Look this up.",
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}
        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=lambda endpoint, credential: FakeClient(endpoint, credential),
            ),
            patch.object(chat, "get_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=[tool]),
            patch.object(chat, "select_initial_tools", return_value=([tool], "full")),
            patch.object(chat, "execute_tool", return_value="LOCAL_TIME"),
            patch.object(chat, "execute_chat_tool", execute_chat_tool),
            patch.object(chat, "save_provider_headers"),
            patch.object(chat, "append_execution_event", side_effect=append_event),
            patch.object(chat, "start_execution"),
            patch.object(chat, "save_message"),
            patch.object(chat, "record_provider_request"),
            patch.object(chat, "record_usage"),
            patch.object(chat, "record_turn_usage"),
            patch.object(chat, "assess_intent", return_value={
                "needs_clarification": False,
                "intent_type": "direct",
                "clarification_context": None,
            }),
            patch.object(chat, "assess_intent_with_model", return_value={
                "needs_clarification": False,
                "intent_type": "direct",
            }),
        ):
            response = chat.chat(request)
            async def collect():
                return [chunk async for chunk in response.body_iterator]
            chunks = asyncio.run(collect())

        return captured_requests, execute_chat_tool, b"".join(
            chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8")
            for chunk in chunks
        ).decode("utf-8")

    def test_default_false_custom_profile_does_not_declare_or_execute_tools(self):
        captured, execute_tool, response_text = self._run_custom_profile_tool_response(
            supports_tools=False
        )
        self.assertEqual(len(captured), 1)
        self.assertNotIn("tools", captured[0])
        self.assertNotIn("tool_choice", captured[0])
        execute_tool.assert_not_called()
        self.assertIn("tool calling is disabled", response_text.lower())

    def test_tool_capability_revocation_after_response_prevents_tool_execution(self):
        captured, execute_tool, response_text = self._run_custom_profile_tool_response(
            supports_tools=True, revoke_before_execution=True
        )
        self.assertEqual(len(captured), 1)
        self.assertIn("tools", captured[0])
        execute_tool.assert_not_called()
        self.assertIn("changed before dispatch", response_text.lower())


if __name__ == "__main__":
    unittest.main()

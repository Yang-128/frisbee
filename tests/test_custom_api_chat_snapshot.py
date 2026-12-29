import asyncio
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import chat
import custom_api_connections as custom
import calendar_approval
import gmail_approval
import task_approval
import providers
from openai.types.chat import ChatCompletion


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
                patch.object(chat, "get_chat_conversation", return_value=conversation),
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
            with custom.custom_api_profile_mutation(connection_id):
                providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v2"
                custom.advance_custom_api_connection_generation(connection_id)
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
            with custom.custom_api_profile_mutation(connection_id):
                custom.update_custom_api_connection(
                    connection_id,
                    self.payload(base_url="https://new-api.example.net/v2"),
                )
                providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v2"
                providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        self._assert_stale_profile_blocks_actual_intent_dispatch(replace_and_reconnect)

    def test_admitted_tool_or_approval_side_effect_blocks_profile_mutation_until_done(self):
        record = custom.create_custom_api_connection(self.payload())
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            return_value=SimpleNamespace(),
        ):
            snapshot = providers.get_custom_api_execution_snapshot(
                connection_id, "model-a"
            )

        side_effect_started = threading.Event()
        release_side_effect = threading.Event()
        mutation_done = threading.Event()
        side_effect_calls = []

        def persist_or_execute(payload):
            self.assertFalse(custom.LOCK._is_owned())
            current = custom.get_custom_api_connection(connection_id)
            side_effect_calls.append((current["base_url"], payload))
            side_effect_started.set()
            if not release_side_effect.wait(5):
                raise AssertionError("side effect barrier was not released")
            return {"persisted": True}

        def mutate_profile():
            custom.update_custom_api_connection(
                connection_id,
                self.payload(base_url="https://new-api.example.net/v2"),
            )
            mutation_done.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            side_effect_future = executor.submit(
                chat._persist_approval_for_turn,
                snapshot,
                persist_or_execute,
                "proposal-payload",
            )
            self.assertTrue(side_effect_started.wait(5))
            mutation_future = executor.submit(mutate_profile)
            self.assertTrue(
                custom._LIFECYCLE_CONDITION.acquire(timeout=5),
                "could not inspect lifecycle condition",
            )
            try:
                self.assertTrue(
                    custom._LIFECYCLE_CONDITION.wait_for(
                        lambda: custom._lifecycle_state(connection_id).waiting_mutations > 0,
                        timeout=5,
                    ),
                    "profile mutation did not queue behind admitted side effect",
                )
                self.assertFalse(mutation_done.is_set())
                self.assertEqual(
                    custom.get_custom_api_connection(connection_id)["base_url"],
                    "https://old-api.example.com/v1",
                )
            finally:
                custom._LIFECYCLE_CONDITION.release()
            release_side_effect.set()
            self.assertEqual(side_effect_future.result(timeout=5), {"persisted": True})
            mutation_future.result(timeout=5)

        self.assertTrue(mutation_done.is_set())
        self.assertEqual(
            side_effect_calls,
            [("https://old-api.example.com/v1", "proposal-payload")],
        )
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://new-api.example.net/v2",
        )

    def test_admitted_tool_execution_blocks_profile_mutation_until_callback_returns(self):
        record = custom.create_custom_api_connection(self.payload())
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            return_value=SimpleNamespace(),
        ):
            snapshot = providers.get_custom_api_execution_snapshot(
                connection_id, "model-a"
            )

        callback_started = threading.Event()
        release_callback = threading.Event()
        mutation_done = threading.Event()
        callback_calls = []

        def execute(_name, _arguments, **_kwargs):
            self.assertFalse(custom.LOCK._is_owned())
            callback_calls.append(
                custom.get_custom_api_connection(connection_id)["base_url"]
            )
            callback_started.set()
            if not release_callback.wait(5):
                raise AssertionError("tool callback barrier was not released")
            return "tool result"

        def mutate_profile():
            custom.update_custom_api_connection(
                connection_id,
                self.payload(base_url="https://tool-replacement.example.net/v2"),
            )
            mutation_done.set()

        with (
            patch.object(chat, "execute_tool", side_effect=execute),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            tool_future = executor.submit(
                chat._execute_tool_for_turn,
                snapshot,
                "mcp_test_tool",
                {},
            )
            self.assertTrue(callback_started.wait(5))
            mutation_future = executor.submit(mutate_profile)
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_mutations > 0,
                    timeout=5,
                ))
            self.assertFalse(mutation_done.is_set())
            self.assertEqual(
                custom.get_custom_api_connection(connection_id)["base_url"],
                "https://old-api.example.com/v1",
            )
            release_callback.set()
            self.assertEqual(tool_future.result(timeout=5), "tool result")
            mutation_future.result(timeout=5)

        self.assertTrue(mutation_done.is_set())
        self.assertEqual(callback_calls, ["https://old-api.example.com/v1"])
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://tool-replacement.example.net/v2",
        )

    def _run_custom_profile_tool_response(
        self, *, supports_tools, revoke_before_execution=False,
        delete_before_execution=False,
    ):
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
        completion = ChatCompletion.model_validate({
            "id": "chatcmpl-custom-api-test",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": "tool-call-1",
                        "type": "function",
                        "function": {"name": "lookup_test", "arguments": "{}"},
                    }],
                },
            }],
            "usage": None,
        })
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

                class FakeLegacyAPIResponse:
                    headers = {}
                    status_code = 200
                    request_id = "request-test"

                    def parse(inner_self):
                        return completion

                FakeLegacyAPIResponse.__module__ = "openai._legacy_response"
                FakeLegacyAPIResponse.__name__ = "LegacyAPIResponse"
                return FakeLegacyAPIResponse()

        def append_event(_run_id, kind, _status, step_id=None, detail=None):
            if (
                (revoke_before_execution or delete_before_execution)
                and kind == "tool_start"
                and step_id == "tool-call-1"
            ):
                if delete_before_execution:
                    self.assertTrue(
                        custom.delete_custom_api_connection(connection_id)
                    )
                else:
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
            patch.object(chat, "get_chat_conversation", return_value=conversation),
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

    def test_profile_deletion_after_response_prevents_ordinary_tool_execution(self):
        captured, execute_tool, response_text = self._run_custom_profile_tool_response(
            supports_tools=True, delete_before_execution=True
        )
        self.assertEqual(len(captured), 1)
        self.assertIn("tools", captured[0])
        execute_tool.assert_not_called()
        self.assertIn("changed before dispatch", response_text.lower())

    def _run_preflight_revocation(self, tool_names):
        record = custom.create_custom_api_connection(self.payload())
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        tool_definitions = [{
            "type": "function",
            "function": {"name": name, "parameters": {"type": "object", "properties": {}}},
        } for name in tool_names]
        proposal_calendar = Mock(return_value={"pending_ids": ["calendar-pending"]})
        proposal_task = Mock(return_value={"pending_id": "task-pending"})
        prepare_only = Mock(return_value={"pending_id": "task-pending"})
        execute_tool = Mock(return_value="unexpected tool execution")

        def revoke_after_assessment(*_args, **_kwargs):
            # Simulate a profile revocation after the intent assessment has
            # completed but before the streaming preflight can persist a card.
            custom.update_custom_api_connection(
                connection_id,
                self.payload(supports_tools=False, supports_image=False),
            )
            return {
                "needs_clarification": False,
                "intent_type": "direct",
            }

        request = chat.ChatRequest(
            conversation_id="snapshot-preflight-conversation",
            message="Create the requested calendar/task proposal.",
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}
        patches = [
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                return_value=SimpleNamespace(),
            ),
            patch.object(chat, "get_chat_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=tool_definitions),
            patch.object(chat, "select_initial_tools", return_value=(tool_definitions, "full")),
            patch.object(chat, "execute_tool", execute_tool),
            patch.object(chat, "weekly_school_actions", return_value=[({"summary": "School"}, "create")]),
            patch.object(chat, "create_pending_calendar_actions", proposal_calendar),
            patch.object(chat, "prepare_only_list_create", prepare_only),
            patch.object(chat, "prepare_google_task_proposal", proposal_task),
            patch.object(chat, "create_pending_gmail_message", Mock()),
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
            patch.object(chat, "assess_intent_with_model", side_effect=revoke_after_assessment),
        ]
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            response = chat.chat(request)

            async def collect():
                return [chunk async for chunk in response.body_iterator]

            asyncio.run(collect())

        return proposal_calendar, prepare_only, proposal_task, execute_tool

    def test_profile_revocation_before_calendar_preflight_creates_no_pending_record(self):
        calendar, _prepare_only, _task, execute = self._run_preflight_revocation(
            ["mcp_create_calendar_events"]
        )
        calendar.assert_not_called()
        execute.assert_not_called()

    def test_profile_revocation_before_google_task_preflight_creates_no_pending_record(self):
        _calendar, prepare_only, task, execute = self._run_preflight_revocation(
            ["mcp_list_google_task_lists", "mcp_propose_google_task_change"]
        )
        prepare_only.assert_not_called()
        task.assert_not_called()
        execute.assert_not_called()

    def _run_model_proposal_race(self, proposal_kind, mutation_kind):
        record = custom.create_custom_api_connection(self.payload())
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        proposal_tools = {
            "calendar": (
                "mcp_create_calendar_events",
                {"events": [{
                    "summary": "Race test event",
                    "start_time": "2026-12-29T10:00:00-08:00",
                    "end_time": "2026-12-29T11:00:00-08:00",
                }]},
            ),
            "task": (
                "mcp_propose_google_task_change",
                {"action": "create", "task_list_id": "list-1", "changes": {"title": "Race test task"}},
            ),
            "gmail": (
                "mcp_send_gmail_message",
                {"to": "recipient@example.com", "subject": "Race test", "body": "No message should be queued."},
            ),
        }
        tool_name, arguments = proposal_tools[proposal_kind]
        tool_call = SimpleNamespace(
            id="proposal-call-1",
            function=SimpleNamespace(
                name=tool_name,
                arguments=json.dumps(arguments),
            ),
        )
        completion = ChatCompletion.model_validate({
            "id": "chatcmpl-proposal-race-test",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "finish_reason": "tool_calls",
                "message": {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [{
                        "id": "proposal-call-1",
                        "type": "function",
                        "function": {
                            "name": tool_name,
                            "arguments": json.dumps(arguments),
                        },
                    }],
                },
            }],
            "usage": None,
        })

        class FakeClient:
            def __init__(self, _endpoint, _credential):
                self.chat = SimpleNamespace(
                    completions=SimpleNamespace(
                        with_raw_response=SimpleNamespace(create=self.create)
                    )
                )

            def with_options(self, **_options):
                return self

            def create(self, **_request):
                class FakeLegacyAPIResponse:
                    headers = {}
                    status_code = 200
                    request_id = "request-proposal-race"

                    def parse(inner_self):
                        return completion

                FakeLegacyAPIResponse.__module__ = "openai._legacy_response"
                FakeLegacyAPIResponse.__name__ = "LegacyAPIResponse"
                return FakeLegacyAPIResponse()

        def revoke_after_response(_run_id, kind, _status, step_id=None, detail=None):
            if kind == "tool_start" and step_id == "proposal-call-1":
                if mutation_kind == "delete":
                    self.assertTrue(custom.delete_custom_api_connection(connection_id))
                elif mutation_kind == "endpoint":
                    custom.update_custom_api_connection(
                        connection_id,
                        self.payload(base_url="https://proposal-replacement.example.net/v2"),
                    )
                elif mutation_kind == "credential":
                    with custom.custom_api_profile_mutation(connection_id):
                        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v2"
                        custom.advance_custom_api_connection_generation(connection_id)
                else:
                    raise AssertionError("unknown mutation case")
            return 1

        tool_definitions = [{
            "type": "function",
            "function": {"name": tool_name, "parameters": {"type": "object", "properties": {}}},
        }]
        calendar_writer = Mock(return_value={"pending_ids": ["pending-calendar"]})
        task_writer = Mock(return_value={"pending_id": "pending-task"})
        gmail_writer = Mock(return_value={"pending_id": "pending-gmail"})
        execute_chat_tool = Mock(return_value="unexpected execution")
        execute_tool = Mock(return_value="LOCAL_TIME")
        request = chat.ChatRequest(
            conversation_id=f"proposal-race-{proposal_kind}-{mutation_kind}",
            message={
                "calendar": "Create this calendar event.",
                "task": "Create a Google Task.",
                "gmail": "Send this email.",
            }[proposal_kind],
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}

        calendar_pending_file = Path(self.directory.name) / (
            f"calendar-{proposal_kind}-{mutation_kind}.json"
        )
        gmail_pending_file = Path(self.directory.name) / (
            f"gmail-{proposal_kind}-{mutation_kind}.json"
        )
        task_pending_db = Path(self.directory.name) / (
            f"tasks-{proposal_kind}-{mutation_kind}.sqlite3"
        )
        patches = [
            patch.object(calendar_approval, "PENDING_FILE", calendar_pending_file),
            patch.object(gmail_approval, "PENDING_FILE", gmail_pending_file),
            patch.object(task_approval, "PENDING_DB", task_pending_db),
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=lambda endpoint, credential: FakeClient(endpoint, credential),
            ),
            patch.object(chat, "get_chat_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=tool_definitions),
            patch.object(chat, "select_initial_tools", return_value=(tool_definitions, "full")),
            patch.object(chat, "execute_tool", execute_tool),
            patch.object(chat, "execute_chat_tool", execute_chat_tool),
            patch.object(chat, "weekly_school_actions", return_value=None),
            patch.object(chat, "prepare_only_list_create", return_value=None),
            patch.object(chat, "create_pending_calendar_actions", calendar_writer),
            patch.object(chat, "prepare_google_task_proposal", task_writer),
            patch.object(chat, "create_pending_gmail_message", gmail_writer),
            patch.object(chat, "save_provider_headers"),
            patch.object(chat, "append_execution_event", side_effect=revoke_after_response),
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
        ]
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            response = chat.chat(request)

            async def collect():
                return [chunk async for chunk in response.body_iterator]

            asyncio.run(collect())

        calendar_writer.assert_not_called()
        task_writer.assert_not_called()
        gmail_writer.assert_not_called()
        execute_chat_tool.assert_not_called()
        execute_tool.assert_called_once_with("mcp_get_current_time", {})
        self.assertFalse(
            calendar_pending_file.exists(),
            "a stale Calendar execution created a pending approval file",
        )
        self.assertFalse(
            gmail_pending_file.exists(),
            "a stale Gmail execution created a pending approval file",
        )
        self.assertFalse(
            task_pending_db.exists(),
            "a stale Google Task execution created a pending approval database",
        )

    def test_model_proposal_persistence_rejects_deletion_endpoint_and_credential_races(self):
        for proposal_kind in ("calendar", "task", "gmail"):
            for mutation_kind in ("delete", "endpoint", "credential"):
                with self.subTest(proposal=proposal_kind, mutation=mutation_kind):
                    self._run_model_proposal_race(proposal_kind, mutation_kind)

    def test_supports_tools_false_keeps_locally_inferred_calendar_approval(self):
        record = custom.create_custom_api_connection(
            self.payload(supports_tools=False, supports_image=False)
        )
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        tool_definitions = [{
            "type": "function",
            "function": {
                "name": "mcp_create_calendar_events",
                "parameters": {"type": "object", "properties": {}},
            },
        }]
        request = chat.ChatRequest(
            conversation_id="supports-tools-false-calendar",
            message=(
                "Put these events in my calendar: "
                "Physics class (repeat: 09:00-10:00 Monday)."
            ),
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}
        calendar_pending_file = Path(self.directory.name) / "pending-calendar.json"
        patches = [
            patch.object(calendar_approval, "PENDING_FILE", calendar_pending_file),
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                return_value=SimpleNamespace(),
            ),
            patch.object(chat, "get_chat_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=tool_definitions),
            patch.object(chat, "execute_tool", return_value="LOCAL_TIME"),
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
            patch.object(chat, "assess_intent_with_model", return_value={
                "needs_clarification": False,
                "intent_type": "direct",
            }),
        ]
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            response = chat.chat(request)
            chunks = asyncio.run(self._collect_streaming_response_body(response))
            full_reply = b"".join(
                chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8")
                for chunk in chunks
            ).decode("utf-8")
            pending = json.loads(calendar_pending_file.read_text(encoding="utf-8"))

        self.assertIn("CALENDAR_APPROVAL:", full_reply)
        self.assertEqual(len(pending), 1)
        saved = next(iter(pending.values()))
        self.assertEqual(saved["conversation_id"], request.conversation_id)
        self.assertEqual(saved["proposal"]["event"]["summary"], "Physics class")
        self.assertEqual(
            saved["proposal"]["event"]["recurrence"],
            ["RRULE:FREQ=WEEKLY;BYDAY=MO"],
        )

    def test_supports_tools_false_keeps_locally_inferred_google_task_approval(self):
        record = custom.create_custom_api_connection(
            self.payload(supports_tools=False, supports_image=False)
        )
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        tool_definitions = [{
            "type": "function",
            "function": {
                "name": name,
                "parameters": {"type": "object", "properties": {}},
            },
        } for name in (
            "mcp_list_google_task_lists",
            "mcp_propose_google_task_change",
        )]
        request = chat.ChatRequest(
            conversation_id="supports-tools-false-task",
            message='Create a Google Task called "Buy groceries" in my only task list.',
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}
        task_pending_db = Path(self.directory.name) / "pending-google-tasks.sqlite3"
        service = Mock()
        service.tasklists.return_value.get.return_value.execute.return_value = {
            "id": "list-1",
            "title": "Personal",
        }
        patches = [
            patch.object(task_approval, "PENDING_DB", task_pending_db),
            patch("google_integrations.get_tasks_service", return_value=service),
            patch("google_integrations.list_google_task_lists", return_value=[
                {"id": "list-1", "title": "Personal"},
            ]),
            patch("google_integrations.validate_google_task_change", return_value={
                "title": "Buy groceries",
            }),
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                return_value=SimpleNamespace(),
            ),
            patch.object(chat, "get_chat_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=tool_definitions),
            patch.object(chat, "execute_tool", return_value="LOCAL_TIME"),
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
            patch.object(chat, "assess_intent_with_model", return_value={
                "needs_clarification": False,
                "intent_type": "direct",
            }),
        ]
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            response = chat.chat(request)
            chunks = asyncio.run(self._collect_streaming_response_body(response))
            full_reply = b"".join(
                chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8")
                for chunk in chunks
            ).decode("utf-8")
            self.assertIn("TASK_APPROVAL:", full_reply)
            marker = full_reply.split("<!--TASK_APPROVAL:", 1)[1].split("-->", 1)[0]
            card = json.loads(marker)
            stored = task_approval.consume_task_proposal(card["pending_id"])

        self.assertTrue(task_pending_db.exists())
        self.assertEqual(stored["task_title"], "Buy groceries")
        self.assertEqual(stored["_conversation_id"], request.conversation_id)

    def test_supports_tools_false_keeps_read_only_gmail_digest(self):
        record = custom.create_custom_api_connection(
            self.payload(supports_tools=False, supports_image=False)
        )
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        tool_definitions = [{
            "type": "function",
            "function": {
                "name": name,
                "parameters": {"type": "object", "properties": {}},
            },
        } for name in (
            "mcp_search_gmail_messages",
            "mcp_get_gmail_message",
            "mcp_get_gmail_thread",
        )]
        request = chat.ChatRequest(
            conversation_id="supports-tools-false-gmail-digest",
            message="Summarize new emails today.",
            provider=connection_id,
            model="model-a",
        )
        conversation = {"id": request.conversation_id, "messages": []}
        gmail_page = json.dumps({
            "messages": [{
                "id": "email-1",
                "thread_id": "thread-1",
                "sender": "University Admissions",
                "subject": "Scholarship deadline",
                "date": "2026-12-28",
                "unread": True,
                "important": False,
                "starred": False,
                "categories": ["INBOX"],
                "snippet": "Please submit the application by Friday.",
            }],
            "next_page_token": None,
        })
        execute_tool = Mock(side_effect=lambda name, arguments:
            gmail_page if name == "mcp_search_gmail_messages" else "LOCAL_TIME"
        )
        completion = ChatCompletion.model_validate({
            "id": "chatcmpl-gmail-digest-test",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "finish_reason": "stop",
                "message": {
                    "role": "assistant",
                    "content": "I found an inbox update.",
                },
            }],
            "usage": None,
        })
        captured_requests = []

        def _make_legacy_response(parsed):
            class FakeLegacyAPIResponse:
                headers = {}
                status_code = 200
                request_id = "request-gmail-digest"

                def parse(inner_self):
                    return parsed

            FakeLegacyAPIResponse.__module__ = "openai._legacy_response"
            FakeLegacyAPIResponse.__name__ = "LegacyAPIResponse"
            return FakeLegacyAPIResponse()

        client = SimpleNamespace(with_options=lambda **_options: client)
        client.chat = SimpleNamespace(
            completions=SimpleNamespace(
                with_raw_response=SimpleNamespace(
                    create=lambda **arguments: (
                        captured_requests.append(arguments)
                        or _make_legacy_response(completion)
                    )
                )
            )
        )

        patches = [
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                return_value=client,
            ),
            patch.object(chat, "get_chat_conversation", return_value=conversation),
            patch.object(chat, "validate_images", side_effect=lambda values: list(values)),
            patch.object(chat, "load_preferences", return_value={"preferences": {"response_verbosity": "balanced"}}),
            patch.object(chat, "get_all_tool_definitions", return_value=tool_definitions),
            patch.object(chat, "execute_tool", execute_tool),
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
            patch.object(chat, "assess_intent_with_model", return_value={
                "needs_clarification": False,
                "intent_type": "direct",
            }),
        ]
        with ExitStack() as stack:
            for patcher in patches:
                stack.enter_context(patcher)
            response = chat.chat(request)
            chunks = asyncio.run(self._collect_streaming_response_body(response))
            full_reply = b"".join(
                chunk if isinstance(chunk, bytes) else str(chunk).encode("utf-8")
                for chunk in chunks
            ).decode("utf-8")

        self.assertIn("Scholarship deadline", full_reply)
        execute_tool.assert_any_call("mcp_search_gmail_messages", {
            "today": True,
            "max_results": 25,
            "page_token": "",
        })
        self.assertNotIn(
            "mcp_send_gmail_message",
            [record.args[0] for record in execute_tool.call_args_list],
        )
        self.assertEqual(len(captured_requests), 1)
        self.assertNotIn("tools", captured_requests[0])
        self.assertNotIn("tool_choice", captured_requests[0])

    async def _collect_streaming_response_body(self, response):
        return [chunk async for chunk in response.body_iterator]



if __name__ == "__main__":
    unittest.main()

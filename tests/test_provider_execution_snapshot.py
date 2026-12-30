import json
import tempfile
import threading
import unittest
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import httpx
import openai
from openai import AsyncOpenAI, OpenAI
from openai.types.chat import ChatCompletion

import custom_api_connections as custom
import providers


class CustomAPIExecutionSnapshotTests(unittest.TestCase):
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

        self.record = custom.create_custom_api_connection(self.payload())
        self.connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[self.connection_id] = "verified"
        self.client_arguments = []
        self.client_patcher = patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=self._make_client,
        )
        self.client_patcher.start()
        self.addCleanup(self.client_patcher.stop)

    @staticmethod
    def payload(**overrides):
        value = {
            "name": "Snapshot Gateway",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["model-a"],
            "default_model": "model-a",
            "supports_tools": True,
            "supports_image": True,
            "enabled": True,
        }
        value.update(overrides)
        return value

    def _make_client(self, endpoint, credential):
        self.client_arguments.append((endpoint, credential))
        return SimpleNamespace(endpoint=endpoint, credential=credential)

    def _snapshot(self):
        return providers.get_custom_api_execution_snapshot(
            self.connection_id, "model-a"
        )

    def _actual_sdk_snapshot(self, http_client):
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            return self._snapshot()

    def _wait_for_lifecycle(self, predicate, timeout=5):
        with custom._LIFECYCLE_CONDITION:
            return custom._LIFECYCLE_CONDITION.wait_for(
                lambda: predicate(custom._lifecycle_state(self.connection_id)),
                timeout=timeout,
            )

    def test_snapshot_binds_identity_generation_endpoint_credential_model_and_capabilities(self):
        snapshot = self._snapshot()
        self.assertEqual(snapshot.provider_id, self.connection_id)
        self.assertEqual(snapshot.profile_id, self.connection_id)
        self.assertEqual(snapshot.profile_name, "Snapshot Gateway")
        self.assertEqual(snapshot.endpoint, "https://api.example.com/v1")
        self.assertEqual(snapshot.credential, "credential-v1")
        self.assertEqual(snapshot.selected_model, "model-a")
        self.assertTrue(snapshot.available)
        self.assertTrue(snapshot.supports_tools)
        self.assertTrue(snapshot.supports_image)
        self.assertEqual(
            (snapshot.client.endpoint, snapshot.client.credential),
            (snapshot.endpoint, snapshot.credential),
        )
        providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_provider_client_binds_explicit_model_instead_of_profile_default(self):
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(model_ids=["model-a", "model-b"], default_model="model-a"),
        )
        captured = []
        with patch.object(
            providers, "guard_custom_api_client",
            side_effect=lambda snapshot: captured.append(snapshot) or object(),
        ):
            client = providers.get_provider_client(self.connection_id, "model-b")
            self.assertIsNotNone(client)
            self.assertEqual(captured[0].selected_model, "model-b")
            with self.assertRaises(ValueError):
                providers.get_provider_client(self.connection_id, "model-not-configured")

    def test_guarded_client_denies_credentials_and_raw_transport_access(self):
        snapshot = self._snapshot()
        raw_transport = object()
        direct_http = Mock()
        object.__setattr__(snapshot, "client", SimpleNamespace(
            api_key="credential-v1",
            http_client=raw_transport,
            _client=raw_transport,
            endpoint=snapshot.endpoint,
            credential=snapshot.credential,
            request=direct_http,
            get=direct_http,
            post=direct_http,
            send=direct_http,
        ))
        guarded = providers.guard_custom_api_client(snapshot)

        for attribute in (
            "api_key", "http_client", "_client", "_resource", "_authorize",
            "_snapshot", "credential", "endpoint", "request", "get",
            "post", "send", "build_request", "__dict__",
        ):
            with self.subTest(attribute=attribute):
                with self.assertRaises(AttributeError):
                    getattr(guarded, attribute)
        direct_http.assert_not_called()

    def test_derived_with_options_client_remains_guarded_after_profile_mutation(self):
        dispatches = []
        snapshot = self._snapshot()
        derived_client = SimpleNamespace(
            api_key="credential-v1",
            http_client=object(),
            _client=object(),
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: dispatches.append("dispatched")
                )
            ),
        )
        object.__setattr__(snapshot, "client", SimpleNamespace(
            with_options=lambda **_kwargs: derived_client,
        ))
        guarded = providers.guard_custom_api_client(snapshot)
        derived = guarded.with_options(timeout=5)

        for attribute in ("api_key", "http_client", "_client", "_resource"):
            with self.subTest(attribute=attribute):
                with self.assertRaises(AttributeError):
                    getattr(derived, attribute)

        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(name="Revoked after with_options"),
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            derived.chat.completions.create(model="model-a", messages=[])
        self.assertEqual(dispatches, [])

    def test_with_options_cannot_replace_snapshot_credential_endpoint_or_transport(self):
        snapshot = self._snapshot()
        derived_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: "authorized",
                )
            )
        )
        derive = Mock(return_value=derived_client)
        object.__setattr__(snapshot, "client", SimpleNamespace(with_options=derive))
        guarded = providers.guard_custom_api_client(snapshot)

        forbidden = {
            "api_key": "attacker-key",
            "base_url": "https://attacker.example/",
            "http_client": object(),
            "default_headers": {"Authorization": "Bearer attacker-key"},
            "extra_headers": {"Authorization": "Bearer attacker-key"},
        }
        for option, value in forbidden.items():
            with self.subTest(option=option):
                with self.assertRaises(TypeError):
                    guarded.with_options(**{option: value})
        derive.assert_not_called()

        derived = guarded.with_options(timeout=4.0, max_retries=0)
        derive.assert_called_once_with(timeout=4.0, max_retries=0)
        self.assertEqual(
            derived.chat.completions.create(model="model-a", messages=[]),
            "authorized",
        )

    def test_stream_wrapper_hides_raw_stream_and_lease_internals(self):
        class FakeOpenAIStream:
            __module__ = "openai._streaming"

            def close(self):
                return None

        FakeOpenAIStream.__name__ = "Stream"
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_kwargs: FakeOpenAIStream()
                )
            )
        ))
        guarded = providers.guard_custom_api_client(snapshot)
        stream = guarded.chat.completions.create(
            model="model-a", messages=[], stream=True
        )
        for attribute in (
            "_resource", "_lease", "_release_lock", "_release_lease",
            "_transfer_lease", "__dict__",
        ):
            with self.subTest(attribute=attribute):
                with self.assertRaises(AttributeError):
                    getattr(stream, attribute)
        stream.close()

    def test_guarded_raw_response_hides_transport_and_preserves_parsed_response(self):
        parsed = {"id": "completion-safe", "choices": []}

        class FakeLegacyAPIResponse:
            headers = {"x-request-id": "request-safe"}
            status_code = 200
            request_id = "request-safe"
            http_response = object()
            _response = object()
            request = SimpleNamespace(headers={"authorization": "Bearer credential-v1"})

            def parse(self):
                return parsed

            def close(self):
                return None

        FakeLegacyAPIResponse.__module__ = "openai._legacy_response"
        FakeLegacyAPIResponse.__name__ = "LegacyAPIResponse"
        raw_response = FakeLegacyAPIResponse()
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_raw_response=SimpleNamespace(
                        create=lambda **_kwargs: raw_response,
                    )
                )
            )
        ))
        guarded = providers.guard_custom_api_client(snapshot)
        response = guarded.chat.completions.with_raw_response.create(
            model="model-a", messages=[]
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["x-request-id"], "request-safe")
        self.assertEqual(response.request_id, "request-safe")
        for attribute in (
            "http_response", "_response", "request", "_resource", "_lease",
            "_release", "__dict__",
        ):
            with self.subTest(attribute=attribute):
                with self.assertRaises(AttributeError):
                    getattr(response, attribute)

        self.assertIs(response.parse(), parsed)
        with self.assertRaisesRegex(RuntimeError, "already been released"):
            response.parse()
        custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after raw parse")
        )

    def test_parsed_stream_does_not_release_entered_streaming_response_context_lease(self):
        class FakeOpenAIStream:
            __module__ = "openai._streaming"

            def __iter__(self):
                yield "chunk"

            def close(self):
                return None

        FakeOpenAIStream.__name__ = "Stream"

        class FakeStreamingResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_exc_info):
                return False

            def parse(self):
                return FakeOpenAIStream()

            def close(self):
                return None

        FakeStreamingResponse.__module__ = "openai._response"
        FakeStreamingResponse.__name__ = "ResponseContextManager"

        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_streaming_response=SimpleNamespace(
                        create=lambda **_kwargs: FakeStreamingResponse()
                    )
                )
            )
        ))
        guarded = providers.guard_custom_api_client(snapshot)
        with guarded.chat.completions.with_streaming_response.create(
            model="model-a", messages=[]
        ) as response:
            stream = response.parse()
            self.assertEqual(list(stream), ["chunk"])
            self.assertTrue(self._wait_for_lifecycle(
                lambda state: state.active_executions == 1
            ))

        self.assertTrue(self._wait_for_lifecycle(
            lambda state: state.active_executions == 0
        ))
        with self.assertRaisesRegex(RuntimeError, "context has ended"):
            list(stream)
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(name="Mutation after response context exit"),
        )

    def test_endpoint_change_after_client_construction_invalidates_snapshot(self):
        snapshot = self._snapshot()
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(base_url="https://new-api.example.net/v2"),
        )
        providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v2"
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)
        self.assertEqual(snapshot.client.endpoint, "https://api.example.com/v1")
        self.assertEqual(snapshot.client.credential, "credential-v1")

    def test_credential_change_during_intent_assessment_invalidates_snapshot(self):
        snapshot = self._snapshot()
        with custom.custom_api_profile_mutation(self.connection_id):
            providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v2"
            custom.advance_custom_api_connection_generation(self.connection_id)
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_profile_deletion_during_execution_preparation_invalidates_snapshot(self):
        snapshot = self._snapshot()
        self.assertTrue(custom.delete_custom_api_connection(self.connection_id))
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_image_capability_revoked_before_dispatch_invalidates_snapshot(self):
        snapshot = self._snapshot()
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(supports_image=False),
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_disable_then_reenable_profile_never_revives_old_snapshot(self):
        snapshot = self._snapshot()
        custom.update_custom_api_connection(
            self.connection_id, self.payload(enabled=False)
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

        custom.update_custom_api_connection(
            self.connection_id, self.payload(enabled=True)
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

        reenabled = self._snapshot()
        self.assertTrue(reenabled.available)
        self.assertGreater(reenabled.generation, snapshot.generation)

    def test_tool_capability_changed_before_dispatch_invalidates_snapshot(self):
        snapshot = self._snapshot()
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(supports_tools=False),
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_endpoint_replacement_followed_by_reconnection_stays_stale(self):
        snapshot = self._snapshot()
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(base_url="https://replacement.example.org/v3"),
        )
        providers.SESSION_PROVIDER_KEYS[self.connection_id] = "reconnected-credential"
        providers.SESSION_PROVIDER_VALIDATION[self.connection_id] = "verified"
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)
        replacement = self._snapshot()
        self.assertEqual(replacement.endpoint, "https://replacement.example.org/v3")
        self.assertEqual(replacement.credential, "reconnected-credential")
        self.assertGreater(replacement.generation, snapshot.generation)

    def test_profile_mutation_waits_until_client_and_snapshot_are_captured(self):
        client_started = threading.Event()
        release_client = threading.Event()
        mutation_started = threading.Event()
        mutation_admitted = threading.Event()

        def blocked_client(endpoint, credential):
            self.client_arguments.append((endpoint, credential))
            client_started.set()
            if not release_client.wait(5):
                raise AssertionError("snapshot client barrier was not released")
            return SimpleNamespace(endpoint=endpoint, credential=credential)

        def mutate_profile():
            mutation_started.set()
            with custom.custom_api_profile_mutation(self.connection_id):
                mutation_admitted.set()
                custom.update_custom_api_connection(
                    self.connection_id,
                    self.payload(
                        base_url="https://new-api.example.net/v2",
                        supports_tools=False,
                    ),
                )
                providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v2"

        with (
            patch.object(
                providers, "_custom_api_client_from_snapshot",
                side_effect=blocked_client,
            ),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            snapshot_future = executor.submit(self._snapshot)
            self.assertTrue(client_started.wait(5))
            mutation_future = executor.submit(mutate_profile)
            self.assertTrue(mutation_started.wait(5))
            self.assertTrue(mutation_admitted.wait(5))
            self.assertFalse(mutation_future.done())
            release_client.set()
            snapshot = snapshot_future.result(timeout=5)
            mutation_future.result(timeout=5)

        self.assertEqual(snapshot.endpoint, "https://api.example.com/v1")
        self.assertEqual(snapshot.credential, "credential-v1")
        self.assertEqual(
            (snapshot.client.endpoint, snapshot.client.credential),
            (snapshot.endpoint, snapshot.credential),
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

    def test_mutation_cannot_commit_between_authorization_and_sdk_callback(self):
        """Pause after snapshot authorization but before the SDK callback."""
        authorized = threading.Event()
        resume_after_authorization = threading.Event()
        callback_started = threading.Event()
        release_callback = threading.Event()
        mutation_started = threading.Event()
        mutation_finished = threading.Event()
        callback_invocations = []
        mutation_errors = []

        class FakeCompletions:
            def create(inner_self, **arguments):
                self.assertFalse(custom.LOCK._is_owned())
                callback_invocations.append({
                    "endpoint": fake_client.endpoint,
                    "credential": fake_client.credential,
                    "arguments": arguments,
                })
                callback_started.set()
                if not release_callback.wait(5):
                    raise AssertionError("SDK callback barrier was not released")
                return "dispatched"

        fake_client = SimpleNamespace(
            endpoint="https://api.example.com/v1",
            credential="credential-v1",
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)
        original_lease = providers.custom_api_execution_lease

        @contextmanager
        def pause_after_authorization(current_snapshot):
            with original_lease(current_snapshot):
                authorized.set()
                if not resume_after_authorization.wait(5):
                    raise AssertionError("authorization barrier was not released")
                yield

        def mutate():
            mutation_started.set()
            try:
                with custom.custom_api_profile_mutation(self.connection_id):
                    with custom.LOCK:
                        providers.SESSION_PROVIDER_KEYS[self.connection_id] = (
                            "credential-v2"
                        )
                        custom.advance_custom_api_connection_generation(
                            self.connection_id
                        )
                mutation_finished.set()
            except BaseException as error:
                mutation_errors.append(error)

        with ThreadPoolExecutor(max_workers=2) as executor:
            with patch.object(
                providers, "custom_api_execution_lease",
                side_effect=pause_after_authorization,
            ):
                dispatch_future = executor.submit(
                    guarded.chat.completions.create,
                    model="model-a",
                    messages=[{"role": "user", "content": "race"}],
                )
                self.assertTrue(authorized.wait(5))
                mutation_future = executor.submit(mutate)
                self.assertTrue(mutation_started.wait(5))
                self.assertTrue(self._wait_for_lifecycle(
                    lambda state: state.waiting_mutations == 1
                ))
                self.assertFalse(mutation_finished.is_set())
                # This resumes the callback only after a writer is queued.
                resume_after_authorization.set()
                self.assertTrue(callback_started.wait(5))
                self.assertFalse(mutation_finished.is_set())
                release_callback.set()
                self.assertEqual(dispatch_future.result(timeout=5), "dispatched")
                mutation_future.result(timeout=5)

        self.assertEqual(mutation_errors, [])
        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(len(callback_invocations), 1)
        self.assertEqual(callback_invocations[0]["endpoint"], "https://api.example.com/v1")
        self.assertEqual(callback_invocations[0]["credential"], "credential-v1")
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            with providers.custom_api_execution_lease(snapshot):
                self.fail("stale execution lease was incorrectly admitted")

    def test_mutation_wins_before_dispatch_and_obsolete_callback_is_never_invoked(self):
        mutation_entered = threading.Event()
        release_mutation = threading.Event()
        dispatch_started = threading.Event()
        callback_invocations = []
        snapshot = self._snapshot()

        class FakeCompletions:
            def create(inner_self, **arguments):
                callback_invocations.append(arguments)
                return "must-not-dispatch"

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate_first():
            with custom.custom_api_profile_mutation(self.connection_id):
                custom.update_custom_api_connection(
                    self.connection_id,
                    self.payload(base_url="https://new-api.example.net/v2"),
                )
                providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v2"
                mutation_entered.set()
                if not release_mutation.wait(5):
                    raise AssertionError("mutation barrier was not released")

        with ThreadPoolExecutor(max_workers=2) as executor:
            mutation_future = executor.submit(mutate_first)
            self.assertTrue(mutation_entered.wait(5))

            def dispatch():
                dispatch_started.set()
                return guarded.chat.completions.create(model="model-a", messages=[])

            dispatch_future = executor.submit(dispatch)
            self.assertTrue(dispatch_started.wait(5))
            self.assertTrue(self._wait_for_lifecycle(
                lambda state: state.waiting_executions == 1
            ))
            release_mutation.set()
            mutation_future.result(timeout=5)
            with self.assertRaises(providers.StaleProviderExecutionSnapshot):
                dispatch_future.result(timeout=5)

        self.assertEqual(callback_invocations, [])

    def test_mutation_waits_for_multiple_active_dispatches_and_proceeds_after_both(self):
        callbacks_started = [threading.Event(), threading.Event()]
        release_callbacks = [threading.Event(), threading.Event()]
        mutation_started = threading.Event()
        mutation_finished = threading.Event()
        callbacks = []
        snapshot = self._snapshot()

        class FakeCompletions:
            def create(inner_self, **arguments):
                index = len(callbacks)
                callbacks.append(arguments)
                self.assertFalse(custom.LOCK._is_owned())
                callbacks_started[index].set()
                if not release_callbacks[index].wait(5):
                    raise AssertionError("callback barrier was not released")
                return index

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            mutation_started.set()
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(supports_tools=False),
            )
            mutation_finished.set()

        with ThreadPoolExecutor(max_workers=3) as executor:
            first = executor.submit(guarded.chat.completions.create, model="a")
            second = executor.submit(
                guarded.with_options(timeout=2).chat.completions.create,
                model="b",
            )
            self.assertTrue(callbacks_started[0].wait(5))
            self.assertTrue(callbacks_started[1].wait(5))
            mutation = executor.submit(mutate)
            self.assertTrue(mutation_started.wait(5))
            self.assertTrue(self._wait_for_lifecycle(
                lambda state: state.active_executions == 2
                and state.waiting_mutations == 1
            ))
            self.assertFalse(mutation_finished.is_set())
            release_callbacks[0].set()
            first.result(timeout=5)
            self.assertFalse(mutation_finished.is_set())
            release_callbacks[1].set()
            second.result(timeout=5)
            mutation.result(timeout=5)

        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(len(callbacks), 2)

    def test_mutation_wait_is_bounded_and_gate_recovers_after_timeout(self):
        snapshot = self._snapshot()
        lease_entered = threading.Event()
        release_lease = threading.Event()

        def hold_execution():
            with providers.custom_api_execution_lease(snapshot):
                lease_entered.set()
                if not release_lease.wait(5):
                    raise AssertionError("execution lease barrier was not released")

        with ThreadPoolExecutor(max_workers=1) as executor:
            execution = executor.submit(hold_execution)
            self.assertTrue(lease_entered.wait(5))
            with self.assertRaises(custom.CustomAPIConnectionBusy):
                with custom.custom_api_profile_mutation(
                    self.connection_id, timeout=0.05
                ):
                    self.fail("a mutation must not enter while a lease is active")
            release_lease.set()
            execution.result(timeout=5)

        updated = custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after bounded wait")
        )[1]
        self.assertEqual(updated["name"], "Mutation after bounded wait")

    def test_sdk_exception_releases_execution_lease(self):
        snapshot = self._snapshot()

        class FakeCompletions:
            def __init__(inner_self):
                inner_self.with_raw_response = SimpleNamespace(
                    create=inner_self.create
                )

            def create(inner_self, **_arguments):
                raise RuntimeError("controlled SDK failure")

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)
        with self.assertRaises(providers.CustomAPIRequestError):
            guarded.chat.completions.with_raw_response.create(model="model-a")

        updated = custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after exception")
        )[1]
        self.assertEqual(updated["name"], "Mutation after exception")

    def test_sdk_cancellation_releases_execution_lease(self):
        import asyncio

        snapshot = self._snapshot()

        class FakeCompletions:
            def create(inner_self, **_arguments):
                raise asyncio.CancelledError()

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)
        with self.assertRaises(asyncio.CancelledError):
            guarded.chat.completions.create(model="model-a", messages=[])

        updated = custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after cancellation")
        )[1]
        self.assertEqual(updated["name"], "Mutation after cancellation")

    def test_stream_classification_exception_releases_execution_lease(self):
        class BrokenStreamWrapper:
            __module__ = "openai._streaming"

            @property
            def close(self):
                raise RuntimeError("broken stream close descriptor")

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    create=lambda **_arguments: BrokenStreamWrapper()
                )
            ),
            with_options=lambda **_options: fake_client,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
            guarded.chat.completions.create(
                model="model-a", messages=[{"role": "user", "content": "test"}]
            )

        # A failed stream classification must not retain the execution lease.
        updated = custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after stream classification failure")
        )[1]
        self.assertEqual(updated["name"], "Mutation after stream classification failure")

    def test_streaming_sdk_result_retains_lease_until_consumed(self):
        callback_started = threading.Event()
        release_body = threading.Event()
        mutation_started = threading.Event()
        mutation_finished = threading.Event()
        callback_inputs = []
        snapshot = self._snapshot()

        class FakeStream:
            def __iter__(inner_self):
                if not release_body.wait(5):
                    raise AssertionError("stream body barrier was not released")
                yield "chunk"

            def close(inner_self):
                return None

        FakeStream.__module__ = "openai._streaming"
        FakeStream.__name__ = "Stream"

        class FakeCompletions:
            def create(inner_self, **arguments):
                callback_inputs.append({
                    "endpoint": snapshot.endpoint,
                    "credential": snapshot.credential,
                    "arguments": arguments,
                })
                callback_started.set()
                return FakeStream()

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=FakeCompletions()),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            mutation_started.set()
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://streaming-replacement.example.net/v2"),
            )
            mutation_finished.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            dispatch = executor.submit(
                guarded.chat.completions.create,
                model="model-a", messages=[], stream=True,
            )
            self.assertTrue(callback_started.wait(5))
            stream = dispatch.result(timeout=5)
            mutation = executor.submit(mutate)
            self.assertTrue(mutation_started.wait(5))
            lifecycle_ready = self._wait_for_lifecycle(
                lambda state: state.active_executions == 1
                and state.waiting_mutations == 1
            )
            self.assertTrue(lifecycle_ready)
            self.assertFalse(mutation_finished.is_set())
            self.assertEqual(callback_inputs[0]["endpoint"], snapshot.endpoint)
            self.assertEqual(callback_inputs[0]["credential"], snapshot.credential)
            release_body.set()
            self.assertEqual(list(stream), ["chunk"])
            mutation.result(timeout=5)

        self.assertTrue(mutation_finished.is_set())

    def test_raw_response_stream_transfers_lease_to_parsed_stream(self):
        callback_started = threading.Event()
        release_body = threading.Event()
        mutation_started = threading.Event()
        mutation_finished = threading.Event()
        snapshot = self._snapshot()

        class FakeStream:
            def __iter__(inner_self):
                if not release_body.wait(5):
                    raise AssertionError("raw-response stream body barrier was not released")
                yield "raw-chunk"

            def close(inner_self):
                return None

        FakeStream.__module__ = "openai._streaming"
        FakeStream.__name__ = "Stream"

        class FakeRawResponse:
            def parse(inner_self):
                return FakeStream()

        FakeRawResponse.__module__ = "openai._legacy_response"
        FakeRawResponse.__name__ = "LegacyAPIResponse"

        class FakeCompletions:
            def create(inner_self, **arguments):
                self.assertIs(arguments.get("stream"), True)
                callback_started.set()
                return FakeRawResponse()

        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_raw_response=SimpleNamespace(create=FakeCompletions().create)
                )
            ),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            mutation_started.set()
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://raw-stream-replacement.example.net/v2"),
            )
            mutation_finished.set()

        with ThreadPoolExecutor(max_workers=2) as executor:
            response = guarded.chat.completions.with_raw_response.create(
                model="model-a", messages=[], stream=True,
            )
            self.assertTrue(callback_started.is_set())
            stream = response.parse()
            del response
            mutation = executor.submit(mutate)
            self.assertTrue(mutation_started.wait(5))
            lifecycle_ready = self._wait_for_lifecycle(
                lambda state: state.active_executions == 1
                and state.waiting_mutations == 1
            )
            self.assertTrue(lifecycle_ready)
            self.assertFalse(mutation_finished.is_set())
            release_body.set()
            self.assertEqual(list(stream), ["raw-chunk"])
            mutation.result(timeout=5)

        self.assertTrue(mutation_finished.is_set())

    def test_streaming_response_context_enter_failure_releases_execution_lease(self):
        snapshot = self._snapshot()

        class FailingStreamingResponseContext:
            def __enter__(inner_self):
                raise RuntimeError("controlled streaming context failure")

            def __exit__(inner_self, *_exc_info):
                return False

        FailingStreamingResponseContext.__module__ = "openai._response"
        FailingStreamingResponseContext.__name__ = "APIResponse"
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(
                completions=SimpleNamespace(
                    with_streaming_response=SimpleNamespace(
                        create=lambda **_arguments: FailingStreamingResponseContext()
                    )
                )
            ),
            with_options=lambda **_options: fake_client,
        )
        object.__setattr__(snapshot, "client", fake_client)
        guarded = providers.guard_custom_api_client(snapshot)

        response_context = guarded.chat.completions.with_streaming_response.create(
            model="model-a", messages=[]
        )
        with self.assertRaises(providers.CustomAPIRequestError):
            response_context.__enter__()
        with self.assertRaisesRegex(RuntimeError, "cannot be entered more than once"):
            response_context.__enter__()

        updated = custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after stream enter failure")
        )[1]
        self.assertEqual(updated["name"], "Mutation after stream enter failure")

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_openai_sdk_raw_response_with_options_holds_lease_through_io(self):
        request_started = threading.Event()
        release_response = threading.Event()
        mutation_started = threading.Event()
        mutation_finished = threading.Event()
        requests = []
        completion_payload = {
            "id": "chatcmpl-lifecycle-test",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "authorized"},
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": 1,
                "completion_tokens": 1,
                "total_tokens": 2,
            },
        }

        def respond(request):
            self.assertFalse(custom.LOCK._is_owned())
            requests.append(request)
            request_started.set()
            if not release_response.wait(5):
                raise AssertionError("mock upstream response barrier was not released")
            return httpx.Response(200, json=completion_payload)

        transport = httpx.MockTransport(respond)
        http_client = httpx.Client(transport=transport)
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            snapshot = self._snapshot()

        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            mutation_started.set()
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://new-api.example.net/v2"),
            )
            mutation_finished.set()

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                dispatch = executor.submit(
                    guarded.with_options(timeout=10, max_retries=0)
                    .chat.completions.with_raw_response.create,
                    model="model-a",
                    messages=[{"role": "user", "content": "actual SDK dispatch"}],
                    max_tokens=16,
                )
                self.assertTrue(request_started.wait(5))
                mutation = executor.submit(mutate)
                self.assertTrue(mutation_started.wait(5))
                self.assertTrue(self._wait_for_lifecycle(
                    lambda state: state.waiting_mutations == 1
                ))
                self.assertFalse(mutation_finished.is_set())
                release_response.set()
                parsed = dispatch.result(timeout=5).parse()
                mutation.result(timeout=5)
        finally:
            release_response.set()
            http_client.close()

        self.assertEqual(parsed.choices[0].message.content, "authorized")
        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(requests[0].headers["authorization"], "Bearer credential-v1")

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_openai_sdk_stream_holds_lease_until_response_consumption(self):
        request_started = threading.Event()
        body_started = threading.Event()
        release_body = threading.Event()
        mutation_finished = threading.Event()
        requests = []
        chunk = {
            "id": "chatcmpl-lifecycle-stream",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "delta": {"content": "streamed"},
                "finish_reason": None,
            }],
        }

        class ControlledByteStream(httpx.SyncByteStream):
            def __iter__(inner_self):
                body_started.set()
                if not release_body.wait(5):
                    raise AssertionError("stream body barrier was not released")
                yield ("data: " + json.dumps(chunk) + "\n\n").encode()
                yield b"data: [DONE]\n\n"

            def close(inner_self):
                return None

        def respond(request):
            self.assertFalse(custom.LOCK._is_owned())
            requests.append(request)
            request_started.set()
            return httpx.Response(
                200,
                stream=ControlledByteStream(),
                headers={"content-type": "text/event-stream"},
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            snapshot = self._snapshot()
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://stream-replacement.example.net/v2"),
            )
            mutation_finished.set()

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                dispatch = executor.submit(
                    guarded.chat.completions.create,
                    model="model-a",
                    messages=[{"role": "user", "content": "stream"}],
                    stream=True,
                )
                self.assertTrue(request_started.wait(5))
                stream = dispatch.result(timeout=5)
                mutation = executor.submit(mutate)
                self.assertTrue(self._wait_for_lifecycle(
                    lambda state: state.active_executions == 1
                    and state.waiting_mutations == 1
                ))
                self.assertFalse(mutation_finished.is_set())
                release_body.set()
                chunks = list(stream)
                self.assertTrue(body_started.is_set())
                mutation.result(timeout=5)
        finally:
            release_body.set()
            http_client.close()

        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(requests[0].headers["authorization"], "Bearer credential-v1")
        self.assertEqual(chunks[0].choices[0].delta.content, "streamed")

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_raw_response_stream_survives_discarding_raw_facade(self):
        request_started = threading.Event()
        body_started = threading.Event()
        release_body = threading.Event()
        mutation_finished = threading.Event()
        requests = []
        chunk = {
            "id": "chatcmpl-raw-lifecycle-stream",
            "object": "chat.completion.chunk",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "delta": {"content": "raw streamed"},
                "finish_reason": None,
            }],
        }

        class ControlledByteStream(httpx.SyncByteStream):
            closed = False

            def __iter__(inner_self):
                body_started.set()
                if inner_self.closed:
                    raise AssertionError("the raw-response facade closed the transferred stream")
                if not release_body.wait(5):
                    raise AssertionError("raw stream body barrier was not released")
                yield ("data: " + json.dumps(chunk) + "\n\n").encode()
                yield b"data: [DONE]\n\n"

            def close(inner_self):
                inner_self.closed = True

        def respond(request):
            self.assertFalse(custom.LOCK._is_owned())
            requests.append(request)
            request_started.set()
            return httpx.Response(
                200,
                stream=ControlledByteStream(),
                headers={"content-type": "text/event-stream"},
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            snapshot = self._snapshot()
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://raw-stream-facade-replacement.example.net/v2"),
            )
            mutation_finished.set()

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                raw = guarded.chat.completions.with_raw_response.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "raw streaming response"}],
                    stream=True,
                )
                self.assertTrue(request_started.wait(5))
                stream = raw.parse()
                with self.assertRaisesRegex(RuntimeError, "already been released"):
                    raw.close()
                del raw  # The returned stream now owns the live HTTP response.
                mutation = executor.submit(mutate)
                self.assertTrue(self._wait_for_lifecycle(
                    lambda state: state.active_executions == 1
                    and state.waiting_mutations == 1
                ))
                self.assertFalse(mutation_finished.is_set())
                release_body.set()
                chunks = list(stream)
                self.assertTrue(body_started.is_set())
                mutation.result(timeout=5)
        finally:
            release_body.set()
            http_client.close()

        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(requests[0].headers["authorization"], "Bearer credential-v1")
        self.assertEqual(chunks[0].choices[0].delta.content, "raw streamed")

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_openai_sdk_with_streaming_response_retains_lease_until_context_exit(self):
        request_started = threading.Event()
        release_body = threading.Event()
        mutation_finished = threading.Event()
        requests = []
        completion_payload = {
            "id": "chatcmpl-lifecycle-context-stream",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "context streamed"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }

        class ControlledByteStream(httpx.SyncByteStream):
            def __iter__(inner_self):
                if not release_body.wait(5):
                    raise AssertionError("streaming response body barrier was not released")
                yield json.dumps(completion_payload).encode()

            def close(inner_self):
                return None

        def respond(request):
            self.assertFalse(custom.LOCK._is_owned())
            requests.append(request)
            request_started.set()
            return httpx.Response(
                200,
                stream=ControlledByteStream(),
                headers={"content-type": "application/json"},
            )

        http_client = httpx.Client(transport=httpx.MockTransport(respond))
        with patch.object(
            providers,
            "_custom_api_client_from_snapshot",
            side_effect=lambda endpoint, credential: OpenAI(
                api_key=credential,
                base_url=endpoint,
                http_client=http_client,
                timeout=10,
                max_retries=0,
            ),
        ):
            snapshot = self._snapshot()
        guarded = providers.guard_custom_api_client(snapshot)

        def mutate():
            custom.update_custom_api_connection(
                self.connection_id,
                self.payload(base_url="https://streaming-response-replacement.example.net/v2"),
            )
            mutation_finished.set()

        parsed = None
        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                # OpenAI SDK 3.51.0 defers the request until context entry.
                response_context = guarded.chat.completions.with_streaming_response.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "context stream"}],
                )
                self.assertFalse(
                    request_started.is_set(),
                    "the HTTP callback must not run before context entry",
                )
                mutation = executor.submit(mutate)
                self.assertTrue(self._wait_for_lifecycle(
                    lambda state: state.active_executions == 1
                    and state.waiting_mutations == 1
                ))
                self.assertFalse(mutation_finished.is_set())

                with response_context as raw_response:
                    self.assertTrue(request_started.wait(5))
                    self.assertEqual(len(requests), 1)
                    self.assertEqual(
                        str(requests[0].url),
                        "https://api.example.com/v1/chat/completions",
                    )
                    self.assertEqual(
                        requests[0].headers["authorization"],
                        "Bearer credential-v1",
                    )
                    release_body.set()
                    parsed = raw_response.parse()
                    # A completed parse does not end the SDK context lifetime.
                    self.assertFalse(mutation_finished.is_set())
                    self.assertTrue(self._wait_for_lifecycle(
                        lambda state: state.active_executions == 1
                        and state.waiting_mutations == 1
                    ))
                mutation.result(timeout=5)
        finally:
            release_body.set()
            http_client.close()

        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(
            custom.get_custom_api_connection(self.connection_id)["base_url"],
            "https://streaming-response-replacement.example.net/v2",
        )
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            str(requests[0].url),
            "https://api.example.com/v1/chat/completions",
        )
        self.assertEqual(requests[0].headers["authorization"], "Bearer credential-v1")
        self.assertEqual(parsed.choices[0].message.content, "context streamed")

        # The context, rather than parse()/close(), owns this lease. Cover
        # parse failures, explicit close, and cancellation while the context
        # is active; a queued profile mutation must wait for context exit.
        import asyncio

        for operation in ("parse_close", "cancel", "async_cancel"):
            with self.subTest(context_operation=operation):
                snapshot = self._snapshot()
                mutation_started = threading.Event()
                mutation_finished = threading.Event()
                class FakeAPIResponse:
                    def __init__(inner_self):
                        inner_self.closed = False
                        inner_self.exited = False

                    def __enter__(inner_self):
                        return inner_self

                    def __exit__(inner_self, *_args):
                        inner_self.exited = True
                        return False

                    async def __aenter__(inner_self):
                        return inner_self

                    async def __aexit__(inner_self, *_args):
                        inner_self.exited = True
                        return False

                    def parse(inner_self):
                        raise RuntimeError("controlled response parse failure")

                    def close(inner_self):
                        inner_self.closed = True

                FakeAPIResponse.__module__ = "openai._response"
                FakeAPIResponse.__name__ = "APIResponse"
                fake_context = FakeAPIResponse()
                fake_client = SimpleNamespace(
                    chat=SimpleNamespace(
                        completions=SimpleNamespace(
                            with_streaming_response=SimpleNamespace(
                                create=lambda **_arguments: fake_context
                            )
                        )
                    ),
                    with_options=lambda **_options: fake_client,
                )
                object.__setattr__(snapshot, "client", fake_client)
                guarded = providers.guard_custom_api_client(snapshot)
                response_context = guarded.chat.completions.with_streaming_response.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "context lifecycle"}],
                )

                with ThreadPoolExecutor(max_workers=2) as executor:
                    mutation = executor.submit(lambda: (
                        mutation_started.set(),
                        custom.update_custom_api_connection(
                            self.connection_id,
                            self.payload(name=f"Mutation after {operation} context"),
                        ),
                        mutation_finished.set(),
                    ))
                    self.assertTrue(mutation_started.wait(5))
                    lifecycle_ready = self._wait_for_lifecycle(
                        lambda state: state.active_executions == 1
                        and state.waiting_mutations == 1
                    )
                    self.assertTrue(
                        lifecycle_ready,
                        "the mutation must reach the lifecycle gate before context work",
                    )
                    if operation == "parse_close":
                        with response_context as raw_response:
                            with self.assertRaises(providers.CustomAPIRequestError):
                                raw_response.parse()
                            raw_response.close()
                            self.assertTrue(fake_context.closed)
                            self.assertFalse(mutation_finished.is_set())
                            self.assertTrue(self._wait_for_lifecycle(
                                lambda state: state.active_executions == 1
                                and state.waiting_mutations == 1
                            ))
                    elif operation == "cancel":
                        with self.assertRaises(asyncio.CancelledError):
                            with response_context:
                                self.assertFalse(mutation_finished.is_set())
                                raise asyncio.CancelledError()
                    else:
                        async def cancel_async_context():
                            with self.assertRaises(asyncio.CancelledError):
                                async with response_context:
                                    self.assertFalse(mutation_finished.is_set())
                                    raise asyncio.CancelledError()

                        asyncio.run(cancel_async_context())
                    mutation.result(timeout=5)

                self.assertTrue(fake_context.exited)
                self.assertTrue(mutation_finished.is_set())



    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_ordinary_parsed_pydantic_response_remains_supported(self):
        payload = {
            "id": "chatcmpl-ordinary-parsed",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "ordinary parsed response"},
                "finish_reason": "stop",
            }],
            "usage": {
                "prompt_tokens": 2,
                "completion_tokens": 3,
                "total_tokens": 5,
            },
        }
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(200, json=payload)
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            completion = guarded.chat.completions.create(
                model="model-a",
                messages=[{"role": "user", "content": "ordinary parsed response"}],
            )
        finally:
            http_client.close()

        self.assertIsInstance(completion, ChatCompletion)
        self.assertEqual(
            completion.choices[0].message.content,
            "ordinary parsed response",
        )
        self.assertEqual(completion.usage.total_tokens, 5)
        self.assertEqual(len(requests), 1)
        self.assertEqual(
            requests[0].headers["authorization"],
            "Bearer credential-v1",
        )
        custom.update_custom_api_connection(
            self.connection_id,
            self.payload(name="Mutation after ordinary parsed response"),
        )

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_raw_response_parse_rejects_httpx_response_target(self):
        payload = {
            "id": "chatcmpl-raw-target",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "safe"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(200, json=payload, headers={"x-request-id": "req-raw"})
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            raw = guarded.chat.completions.with_raw_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "raw parse target"}],
            )
            self.assertEqual(raw.status_code, 200)
            self.assertEqual(raw.request_id, "req-raw")
            self.assertEqual(raw.headers["x-request-id"], "req-raw")
            response_type = openai._legacy_response.httpx2.Response
            with self.assertRaisesRegex(TypeError, "Raw HTTP"):
                raw.parse(to=response_type)
            for attribute in ("http_response", "request", "response", "http_request"):
                with self.subTest(attribute=attribute):
                    with self.assertRaises(AttributeError):
                        getattr(raw, attribute)
        finally:
            http_client.close()
        self.assertEqual(len(requests), 1)
        custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after denied raw parse")
        )

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_streaming_response_parse_rejects_httpx_response_target(self):
        payload = {
            "id": "chatcmpl-streaming-raw-target",
            "object": "chat.completion",
            "created": 1,
            "model": "model-a",
            "choices": [{
                "index": 0,
                "message": {"role": "assistant", "content": "safe"},
                "finish_reason": "stop",
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        }
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(200, json=payload, headers={"x-request-id": "req-stream"})
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            context = guarded.chat.completions.with_streaming_response.create(
                model="model-a",
                messages=[{"role": "user", "content": "streaming parse target"}],
            )
            with context as response:
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.request_id, "req-stream")
                self.assertEqual(response.headers["x-request-id"], "req-stream")
                with self.assertRaisesRegex(TypeError, "Raw HTTP"):
                    response.parse(to=openai._response.httpx2.Response)
                for attribute in ("http_response", "request", "response", "http_request"):
                    with self.subTest(attribute=attribute):
                        with self.assertRaises(AttributeError):
                            getattr(response, attribute)
        finally:
            http_client.close()
        self.assertEqual(len(requests), 1)
        custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after denied stream parse")
        )

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_binary_file_response_is_not_returned(self):
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(
                        200,
                        content=b"private-binary-content",
                        headers={"content-type": "application/octet-stream"},
                    )
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                guarded.files.content("file-private")
        finally:
            http_client.close()
        self.assertEqual(len(requests), 1)
        custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after denied binary response")
        )

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_cursor_page_is_not_returned_or_reusable(self):
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(
                        200,
                        json={"object": "list", "data": [], "has_more": True},
                    )
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                guarded.files.list(limit=1)
        finally:
            http_client.close()
        self.assertEqual(len(requests), 1)
        custom.update_custom_api_connection(
            self.connection_id, self.payload(name="Mutation after denied page")
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            guarded.files.list(limit=1)
        self.assertEqual(len(requests), 1)

    def test_realtime_resource_is_not_part_of_custom_sdk_interface(self):
        snapshot = self._snapshot()
        realtime_connect = Mock()
        client = SimpleNamespace(realtime=SimpleNamespace(connect=realtime_connect))
        object.__setattr__(snapshot, "client", client)
        guarded = providers.guard_custom_api_client(snapshot)
        with self.assertRaises(AttributeError):
            _ = guarded.realtime
        realtime_connect.assert_not_called()

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_realtime_resource_is_denied_before_manager_creation(self):
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(200, json={})
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            with self.assertRaises(AttributeError):
                _ = guarded.realtime
            with self.assertRaises(AttributeError):
                guarded.realtime.connect(model="model-a")
        finally:
            http_client.close()
        self.assertEqual(requests, [])

    def test_ordinary_resource_attributes_do_not_expose_the_sdk_client(self):
        snapshot = self._snapshot()
        original_client = SimpleNamespace(
            api_key="credential-v1",
            http_client=object(),
            chat=SimpleNamespace(completions=SimpleNamespace(create=Mock())),
        )
        object.__setattr__(snapshot, "client", original_client)
        guarded = providers.guard_custom_api_client(snapshot)
        for expression in ("_client", "client", "api_key", "http_client", "request", "send"):
            with self.subTest(expression=expression):
                with self.assertRaises(AttributeError):
                    getattr(guarded, expression)
        with self.assertRaises(AttributeError):
            getattr(guarded.chat, "_client")

    def test_documented_same_process_reflection_limit_is_reproducible(self):
        snapshot = self._snapshot()
        original_client = SimpleNamespace(api_key="credential-v1")
        object.__setattr__(snapshot, "client", original_client)
        guarded = providers.guard_custom_api_client(snapshot)

        # This is an explicit threat-model test, not an accepted security path:
        # arbitrary Python in this interpreter can bypass ordinary attribute
        # guards. The supported boundary assumes callers cannot execute such
        # reflection against application objects.
        recovered = object.__getattribute__(
            guarded, "_AuthorizedSDKResource__resource"
        )
        self.assertIs(recovered, original_client)

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_actual_sdk_error_does_not_retain_credential_bearing_http_objects(self):
        requests = []
        http_client = httpx.Client(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(
                        401,
                        json={"error": {"message": "credential-v1 must not escape"}},
                    )
                )
            )
        )
        snapshot = self._actual_sdk_snapshot(http_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            with self.assertRaises(providers.CustomAPIRequestError) as captured:
                guarded.chat.completions.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "trigger sanitized API error"}],
                )
        finally:
            http_client.close()
        error = captured.exception
        self.assertNotIn("credential-v1", str(error))
        self.assertFalse(hasattr(error, "request"))
        self.assertFalse(hasattr(error, "response"))
        self.assertIsNone(error.__context__)
        self.assertIsNone(error.__cause__)
        self.assertEqual(error.status_code, 401)
        self.assertEqual(len(requests), 1)

    @unittest.skipUnless(
        getattr(openai, "__version__", None) == "3.51.0",
        "requires the pinned OpenAI SDK 3.51.0; CI installs requirements.txt",
    )
    def test_async_openai_client_is_not_an_exposed_dispatch_surface(self):
        requests = []
        async_http_client = httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: (
                    requests.append(request)
                    or httpx.Response(200, json={"data": []})
                )
            )
        )
        async_client = AsyncOpenAI(
            api_key="credential-v1",
            base_url="https://api.example.com/v1",
            http_client=async_http_client,
            max_retries=0,
        )
        snapshot = self._snapshot()
        object.__setattr__(snapshot, "client", async_client)
        guarded = providers.guard_custom_api_client(snapshot)
        try:
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                guarded.chat.completions.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "async is not exposed"}],
                )
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                guarded.chat.completions.with_raw_response.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "async raw is not exposed"}],
                )
            with self.assertRaises(providers.UnsupportedCustomAPIResponseError):
                guarded.chat.completions.with_streaming_response.create(
                    model="model-a",
                    messages=[{"role": "user", "content": "async deferred context is not exposed"}],
                )
        finally:
            import asyncio
            asyncio.run(async_client.close())
        self.assertEqual(requests, [])

    def test_safe_nested_models_and_detached_response_values_remain_supported(self):
        class SafeModel(openai.BaseModel):
            label: str
            count: int

        self.assertTrue(providers._is_supported_sdk_value(
            SafeModel(label="safe", count=3)
        ))
        self.assertTrue(providers._is_supported_sdk_value(
            {"label": "safe", "items": [1, "two", None]}
        ))
        self.assertFalse(providers._is_supported_sdk_value(
            {"nested": httpx.Response(200, headers={"authorization": "Bearer secret"})}
        ))

if __name__ == "__main__":
    unittest.main()

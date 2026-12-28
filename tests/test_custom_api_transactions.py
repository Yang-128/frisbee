import os
import tempfile
import unittest

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException
from starlette.datastructures import URL

import app
import custom_api_connections as custom
import providers
from provider_keychain import KeychainError


class CustomAPITransactionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "custom-connections.json"
        patcher = patch.object(custom, "CONFIG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

        for mapping in (
            providers.SESSION_PROVIDER_KEYS,
            providers.SESSION_PROVIDER_VALIDATION,
        ):
            patcher = patch.dict(mapping, {}, clear=True)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.read_patcher = patch("providers.read_saved_credential", return_value=None)
        self.read_patcher.start()
        self.addCleanup(self.read_patcher.stop)

        self.request = SimpleNamespace(
            client=SimpleNamespace(host="127.0.0.1"),
            url=URL("http://127.0.0.1:8000"),
            headers={"origin": "http://127.0.0.1:8000"},
        )
        self.record = custom.create_custom_api_connection(self.payload())

    def payload(self, **overrides):
        value = {
            "name": "Gateway",
            "base_url": "https://api.example.com/v1",
            "model_ids": ["model-a"],
            "default_model": "model-a",
            "supports_tools": True,
            "supports_image": False,
            "enabled": True,
        }
        value.update(overrides)
        return value

    def update(self, **overrides):
        return app.update_custom_api_connection_endpoint(
            self.record["id"], self.request, self.payload(**overrides)
        )

    def test_create_keychain_save_failure_never_registers_connection(self):
        original_ids = {item["id"] for item in custom.list_custom_api_connections()}
        with (
            patch("app.validate_provider_key", return_value="verified"),
            patch(
                "app.save_saved_credential",
                side_effect=KeychainError("simulated Keychain failure"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                app.create_custom_api_connection_endpoint(
                    self.request,
                    {**self.payload(), "key": "new-secret", "persist_key": True},
                )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(
            {item["id"] for item in custom.list_custom_api_connections()},
            original_ids,
        )
        self.assertFalse(providers.SESSION_PROVIDER_KEYS)

    def test_create_registry_failure_cleans_new_session_credential(self):
        with (
            patch("app.validate_provider_key", return_value="verified"),
            patch(
                "app.create_custom_api_connection",
                side_effect=custom.CustomAPIConnectionPersistenceError("disk failure"),
            ),
            patch("app.delete_saved_credential") as delete_saved,
        ):
            with self.assertRaises(HTTPException) as raised:
                app.create_custom_api_connection_endpoint(
                    self.request,
                    {**self.payload(), "key": "new-secret"},
                )
        self.assertEqual(raised.exception.status_code, 503)
        self.assertFalse(providers.SESSION_PROVIDER_KEYS)
        self.assertFalse(providers.SESSION_PROVIDER_VALIDATION)
        delete_saved.assert_called_once()

    def test_endpoint_update_registry_failure_restores_saved_and_session_credentials(self):
        connection_id = self.record["id"]
        generation_before = custom.PROFILE_GENERATIONS[connection_id]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "old-session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        saved = {"key": "old-keychain-key", "state": "verified"}

        with (
            patch("app.read_saved_credential", return_value=saved),
            patch("app.delete_saved_credential") as delete,
            patch("app.save_saved_credential") as save,
            patch(
                "app.update_custom_api_connection",
                side_effect=custom.CustomAPIConnectionPersistenceError("simulated disk failure"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                self.update(base_url="https://new-api.example.net/v2")

        self.assertEqual(raised.exception.status_code, 503)
        delete.assert_called_once_with(connection_id)
        save.assert_called_once_with(connection_id, "old-keychain-key", "verified")
        self.assertEqual(providers.SESSION_PROVIDER_KEYS[connection_id], "old-session-key")
        self.assertEqual(providers.SESSION_PROVIDER_VALIDATION[connection_id], "verified")
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://api.example.com/v1",
        )
        self.assertEqual(custom.PROFILE_GENERATIONS[connection_id], generation_before)

    def test_keychain_delete_failure_keeps_endpoint_and_restores_credential_state(self):
        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        saved = {"key": "keychain-key", "state": "verified"}

        with (
            patch("app.read_saved_credential", return_value=saved),
            patch(
                "app.delete_saved_credential",
                side_effect=KeychainError("Keychain unavailable"),
            ),
            patch("app.save_saved_credential") as save,
        ):
            with self.assertRaises(HTTPException) as raised:
                self.update(base_url="https://new-api.example.net/v2")

        self.assertEqual(raised.exception.status_code, 503)
        save.assert_called_once_with(connection_id, "keychain-key", "verified")
        self.assertEqual(providers.SESSION_PROVIDER_KEYS[connection_id], "session-key")
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://api.example.com/v1",
        )

    def test_keychain_read_failure_aborts_before_any_mutation(self):
        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "session-key"
        with (
            patch("app.read_saved_credential", side_effect=KeychainError("locked")),
            patch("app.delete_saved_credential") as delete,
        ):
            with self.assertRaises(HTTPException) as raised:
                self.update(base_url="https://new-api.example.net/v2")
        self.assertEqual(raised.exception.status_code, 503)
        delete.assert_not_called()
        self.assertEqual(providers.SESSION_PROVIDER_KEYS[connection_id], "session-key")
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://api.example.com/v1",
        )

    def test_delete_registry_failure_restores_connection_credentials(self):
        connection_id = self.record["id"]
        generation_before = custom.PROFILE_GENERATIONS[connection_id]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        saved = {"key": "saved-key", "state": "verified"}

        with (
            patch("app.read_saved_credential", return_value=saved),
            patch("app.delete_saved_credential") as delete,
            patch("app.save_saved_credential") as save,
            patch(
                "app.delete_custom_api_connection",
                side_effect=custom.CustomAPIConnectionPersistenceError("simulated disk failure"),
            ),
        ):
            with self.assertRaises(HTTPException) as raised:
                app.delete_custom_api_connection_endpoint(connection_id, self.request)

        self.assertEqual(raised.exception.status_code, 503)
        delete.assert_called_once_with(connection_id)
        save.assert_called_once_with(connection_id, "saved-key", "verified")
        self.assertEqual(providers.SESSION_PROVIDER_KEYS[connection_id], "session-key")
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://api.example.com/v1",
        )
        self.assertEqual(custom.PROFILE_GENERATIONS[connection_id], generation_before)

    def test_registry_temporary_creation_write_fsync_and_replace_failures_preserve_previous_file(self):
        connection_id = self.record["id"]
        previous = self.path.read_bytes()

        with patch.object(custom.tempfile, "NamedTemporaryFile", side_effect=OSError("temp failure")):
            with self.assertRaises(custom.CustomAPIConnectionPersistenceError):
                custom.update_custom_api_connection(
                    connection_id, self.payload(name="After temp failure")
                )
        self.assertEqual(self.path.read_bytes(), previous)

        def failing_temporary_file(**kwargs):
            path = Path(kwargs["dir"]) / (kwargs["prefix"] + "write-failure")
            path.write_bytes(b"")
            class FailWrite:
                name = str(path)
                def __enter__(self):
                    return self
                def __exit__(self, *args):
                    return False
                def write(self, _raw):
                    raise OSError("write failure")
                def flush(self):
                    return None
                def fileno(self):
                    return -1
            return FailWrite()

        with patch.object(
            custom.tempfile, "NamedTemporaryFile",
            side_effect=failing_temporary_file,
        ):
            with self.assertRaises(custom.CustomAPIConnectionPersistenceError):
                custom.update_custom_api_connection(
                    connection_id, self.payload(name="After write failure")
                )
        self.assertEqual(self.path.read_bytes(), previous)

        with patch.object(custom.os, "fsync", side_effect=OSError("fsync failure")):
            with self.assertRaises(custom.CustomAPIConnectionPersistenceError):
                custom.update_custom_api_connection(
                    connection_id, self.payload(name="After fsync failure")
                )
        self.assertEqual(self.path.read_bytes(), previous)

        with patch.object(custom.os, "replace", side_effect=OSError("replace failure")):
            with self.assertRaises(custom.CustomAPIConnectionPersistenceError):
                custom.update_custom_api_connection(
                    connection_id, self.payload(name="After replace failure")
                )
        self.assertEqual(self.path.read_bytes(), previous)

        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["name"], "Gateway"
        )


    def test_custom_provider_client_captures_endpoint_and_credential_atomically(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "old-endpoint-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        initial_config_captured = threading.Event()
        release_config = threading.Event()
        original_provider_config = providers.provider_config
        call_count = 0

        def pause_after_initial_config(provider):
            nonlocal call_count
            config = original_provider_config(provider)
            call_count += 1
            if call_count == 1:
                initial_config_captured.set()
                if not release_config.wait(5):
                    raise AssertionError("profile snapshot barrier was not released")
            return config

        with (
            patch.object(
                providers, "provider_config", side_effect=pause_after_initial_config
            ),
            patch.object(app, "read_saved_credential", return_value=None),
            patch.object(app, "delete_saved_credential"),
            patch.object(providers, "OpenAI") as sdk,
            patch.object(providers, "ValidatedHTTPTransport"),
            patch.object(providers.httpx, "Client"),
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            future = executor.submit(
                providers.get_provider_client, connection_id
            )
            self.assertTrue(
                initial_config_captured.wait(5),
                "inference did not capture the initial profile",
            )

            # Complete the endpoint mutation and simulate a successful
            # reconnect before the in-flight client construction resumes.
            app.update_custom_api_connection_endpoint(
                connection_id,
                self.request,
                self.payload(base_url="https://new-endpoint.example.net/v2"),
            )
            with patch.object(app, "validate_provider_key", return_value="verified"):
                app.connect_provider(
                    connection_id, self.request, {"key": "new-endpoint-key"}
                )
            release_config.set()
            future.result(timeout=5)

        self.assertEqual(
            sdk.call_args.kwargs["base_url"],
            "https://new-endpoint.example.net/v2",
        )
        self.assertEqual(sdk.call_args.kwargs["api_key"], "new-endpoint-key")

    def test_credential_connect_and_disconnect_wait_for_active_execution_lease(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "old-session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        snapshot = providers.get_custom_api_execution_snapshot(
            connection_id, "model-a"
        )
        dispatch_entered = threading.Event()
        release_dispatch = threading.Event()
        validation_finished = threading.Event()
        connect_finished = threading.Event()

        def admitted_execution(current_snapshot, entered, release):
            with providers.custom_api_execution_lease(current_snapshot):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("active SDK dispatch barrier was not released")

        def validate_replacement(*_args, **_kwargs):
            validation_finished.set()
            return "verified"

        with ThreadPoolExecutor(max_workers=2) as executor:
            dispatch = executor.submit(
                admitted_execution, snapshot, dispatch_entered, release_dispatch
            )
            self.assertTrue(dispatch_entered.wait(5))
            with (
                patch.object(app, "validate_provider_key", side_effect=validate_replacement),
                patch.object(app, "read_saved_credential", return_value=None),
            ):
                connect = executor.submit(
                    app.connect_provider,
                    connection_id,
                    self.request,
                    {"key": "new-session-key"},
                )
                self.assertTrue(validation_finished.wait(5))
                with custom._LIFECYCLE_CONDITION:
                    self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                        lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                        timeout=5,
                    ))
                self.assertEqual(
                    providers.SESSION_PROVIDER_KEYS[connection_id],
                    "old-session-key",
                )
                self.assertFalse(connect.done())
                release_dispatch.set()
                dispatch.result(timeout=5)
                connect.result(timeout=5)
                connect_finished.set()

        self.assertTrue(connect_finished.is_set())
        self.assertEqual(
            providers.SESSION_PROVIDER_KEYS[connection_id], "new-session-key"
        )
        with self.assertRaises(providers.StaleProviderExecutionSnapshot):
            providers.assert_custom_api_execution_snapshot_current(snapshot)

        # Keychain persistence follows the same mutation gate. The session
        # credential is removed only after the active execution drains.
        persisted_snapshot = providers.get_custom_api_execution_snapshot(
            connection_id, "model-a"
        )
        dispatch_entered.clear()
        release_dispatch.clear()
        persisted = Mock()
        with ThreadPoolExecutor(max_workers=2) as executor:
            dispatch = executor.submit(
                admitted_execution, persisted_snapshot,
                dispatch_entered, release_dispatch,
            )
            self.assertTrue(dispatch_entered.wait(5))
            with (
                patch.object(app, "validate_provider_key", return_value="verified"),
                patch.object(app, "read_saved_credential", return_value=None),
                patch.object(app, "save_saved_credential", persisted),
            ):
                connect = executor.submit(
                    app.connect_provider,
                    connection_id,
                    self.request,
                    {"key": "keychain-credential", "persist_key": True},
                )
                with custom._LIFECYCLE_CONDITION:
                    self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                        lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                        timeout=5,
                    ))
                self.assertIn(connection_id, providers.SESSION_PROVIDER_KEYS)
                self.assertFalse(connect.done())
                release_dispatch.set()
                dispatch.result(timeout=5)
                connect.result(timeout=5)

        persisted.assert_called_once_with(
            connection_id, "keychain-credential", "verified"
        )
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)

        # Disconnect cannot clear a session credential while an admitted
        # request still holds its execution lease.
        providers.SESSION_PROVIDER_KEYS[connection_id] = "disconnect-session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        disconnect_snapshot = providers.get_custom_api_execution_snapshot(
            connection_id, "model-a"
        )
        dispatch_entered.clear()
        release_dispatch.clear()
        disconnect_finished = threading.Event()
        with ThreadPoolExecutor(max_workers=2) as executor:
            dispatch = executor.submit(
                admitted_execution, disconnect_snapshot,
                dispatch_entered, release_dispatch,
            )
            self.assertTrue(dispatch_entered.wait(5))
            with (
                patch.object(app, "read_saved_credential", return_value=None),
                patch.object(app, "delete_saved_credential"),
            ):
                def disconnect():
                    result = app.disconnect_provider(connection_id, self.request)
                    disconnect_finished.set()
                    return result

                disconnect_future = executor.submit(disconnect)
                with custom._LIFECYCLE_CONDITION:
                    self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                        lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                        timeout=5,
                    ))
                self.assertFalse(disconnect_finished.is_set())
                self.assertEqual(
                    providers.SESSION_PROVIDER_KEYS[connection_id],
                    "disconnect-session-key",
                )
                release_dispatch.set()
                dispatch.result(timeout=5)
                disconnect_future.result(timeout=5)

        self.assertTrue(disconnect_finished.is_set())
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_VALIDATION)

    def test_disconnect_wins_before_dispatch_authorization_and_blocks_old_callback(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "disconnect-race-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"

        class FakeCompletions:
            def __init__(inner_self):
                inner_self.invocations = []

            def create(inner_self, **arguments):
                inner_self.invocations.append(arguments)
                return "must-not-dispatch"

        completions = FakeCompletions()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=completions),
            with_options=lambda **_options: fake_client,
        )
        with patch.object(
            providers, "_custom_api_client_from_snapshot", return_value=fake_client
        ):
            snapshot = providers.get_custom_api_execution_snapshot(
                connection_id, "model-a"
            )
        guarded = providers.guard_custom_api_client(snapshot)

        deletion_started = threading.Event()
        release_deletion = threading.Event()
        disconnect_finished = threading.Event()

        def blocked_delete(_provider):
            deletion_started.set()
            if not release_deletion.wait(5):
                raise AssertionError("disconnect credential barrier was not released")

        def disconnect():
            try:
                return app.disconnect_provider(connection_id, self.request)
            finally:
                disconnect_finished.set()

        with (
            patch.object(app, "read_saved_credential", return_value=None),
            patch.object(app, "delete_saved_credential", side_effect=blocked_delete),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            disconnect_future = executor.submit(disconnect)
            self.assertTrue(deletion_started.wait(5))

            dispatch_future = executor.submit(
                guarded.chat.completions.create,
                model="model-a",
                messages=[{"role": "user", "content": "dispatch after disconnect"}],
            )
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_executions == 1,
                    timeout=5,
                ))
            self.assertFalse(disconnect_finished.is_set())
            self.assertFalse(dispatch_future.done())
            release_deletion.set()
            disconnect_future.result(timeout=5)
            with self.assertRaises(providers.StaleProviderExecutionSnapshot):
                dispatch_future.result(timeout=5)

        self.assertTrue(disconnect_finished.is_set())
        self.assertEqual(completions.invocations, [])
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)

    def test_disconnect_keychain_failure_restores_session_and_saved_credentials(self):
        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        saved = {"key": "keychain-key", "state": "verified"}

        with (
            patch("app.read_saved_credential", return_value=saved),
            patch(
                "app.delete_saved_credential",
                side_effect=KeychainError("Keychain unavailable"),
            ),
            patch("app.save_saved_credential") as save,
        ):
            with self.assertRaises(HTTPException) as raised:
                app.disconnect_provider(connection_id, self.request)

        self.assertEqual(raised.exception.status_code, 503)
        save.assert_called_once_with(connection_id, "keychain-key", "verified")
        self.assertEqual(providers.SESSION_PROVIDER_KEYS[connection_id], "session-key")
        self.assertEqual(
            providers.SESSION_PROVIDER_VALIDATION[connection_id], "verified"
        )
        self.assertIsNotNone(custom.get_custom_api_connection(connection_id))


    def test_originless_get_and_custom_credential_races(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        connection_id = self.record["id"]
        app._CUSTOM_API_CREDENTIAL_GENERATIONS.clear()

        # A profile remains readable from durable registry state after
        # in-memory session credentials are cleared (application restart).
        providers.SESSION_PROVIDER_KEYS.clear()
        providers.SESSION_PROVIDER_VALIDATION.clear()
        originless_get = SimpleNamespace(
            method="GET",
            client=SimpleNamespace(host="127.0.0.1"),
            url=URL("http://127.0.0.1:8000"),
            headers={"sec-fetch-site": "same-origin"},
        )
        listed = app.list_custom_api_connections_endpoint(originless_get)
        self.assertIn(connection_id, {item["id"] for item in listed["connections"]})

        # Same-origin writes are accepted only when they carry the Origin.
        for method in ("POST", "PUT", "DELETE"):
            with self.subTest(method=method):
                app.require_local_provider_request(SimpleNamespace(
                    method=method,
                    client=SimpleNamespace(host="127.0.0.1"),
                    url=URL("http://127.0.0.1:8000"),
                    headers={"origin": "http://127.0.0.1:8000"},
                ))
        with self.assertRaises(HTTPException):
            app.require_local_provider_request(SimpleNamespace(
                method="GET",
                client=SimpleNamespace(host="127.0.0.1"),
                url=URL("http://127.0.0.1:8000"),
                headers={"sec-fetch-site": "cross-site"},
            ))
        with self.assertRaises(HTTPException):
            app.require_local_provider_request(SimpleNamespace(
                method="POST",
                client=SimpleNamespace(host="127.0.0.1"),
                url=URL("http://127.0.0.1:8000"),
                headers={"sec-fetch-site": "same-origin"},
            ))
        with self.assertRaises(HTTPException):
            app.require_local_provider_request(SimpleNamespace(
                method="PUT",
                client=SimpleNamespace(host="192.0.2.44"),
                url=URL("http://127.0.0.1:8000"),
                headers={"origin": "http://127.0.0.1:8000"},
            ))
        with self.assertRaises(HTTPException):
            app.update_custom_api_connection_endpoint(
                connection_id,
                SimpleNamespace(
                    method="PUT",
                    client=SimpleNamespace(host="127.0.0.1"),
                    url=URL("http://127.0.0.1:8000"),
                    headers={"origin": "https://attacker.example"},
                ),
                self.payload(base_url="https://attacker.example/v1"),
            )
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://api.example.com/v1",
        )

        # A profile mutation cannot commit while custom credential validation
        # is using the captured endpoint. After validation, either writer may
        # acquire the gate first; both outcomes must leave no stale credential.
        entered = threading.Event()
        release = threading.Event()
        mutation_finished = threading.Event()

        def paused_validation(*args, **kwargs):
            self.assertFalse(custom.LOCK._is_owned())
            entered.set()
            if not release.wait(5):
                raise AssertionError("validation barrier was not released")
            return "verified"

        save = Mock()
        with (
            patch.object(app, "validate_provider_key", side_effect=paused_validation),
            patch.object(app, "read_saved_credential", return_value=None),
            patch.object(app, "delete_saved_credential"),
            patch.object(app, "save_saved_credential", save),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            connect_future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "new-key"},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")

            def replace_endpoint():
                try:
                    return app.update_custom_api_connection_endpoint(
                        connection_id, self.request,
                        self.payload(base_url="https://replacement.example.net/v2"),
                    )
                finally:
                    mutation_finished.set()

            mutation_future = executor.submit(replace_endpoint)
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                    timeout=5,
                ))
            self.assertFalse(mutation_finished.is_set())
            self.assertEqual(
                custom.get_custom_api_connection(connection_id)["base_url"],
                "https://api.example.com/v1",
            )
            release.set()
            try:
                connect_future.result(timeout=5)
            except HTTPException as error:
                self.assertEqual(error.status_code, 409)
            mutation_future.result(timeout=5)
        self.assertTrue(mutation_finished.is_set())
        self.assertEqual(
            custom.get_custom_api_connection(connection_id)["base_url"],
            "https://replacement.example.net/v2",
        )
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)

        # Deletion also waits for a validation lease and cannot leave an
        # orphan session or Keychain credential regardless of writer order.
        entered = threading.Event()
        release = threading.Event()
        deletion_finished = threading.Event()

        def paused_delete_validation(*args, **kwargs):
            self.assertFalse(custom.LOCK._is_owned())
            entered.set()
            if not release.wait(5):
                raise AssertionError("validation barrier was not released")
            return "verified"

        save = Mock()
        with (
            patch.object(app, "validate_provider_key", side_effect=paused_delete_validation),
            patch.object(app, "read_saved_credential", return_value=None),
            patch.object(app, "delete_saved_credential"),
            patch.object(app, "save_saved_credential", save),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            connect_future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "orphan-key", "persist_key": True},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")

            def delete_profile():
                try:
                    return app.delete_custom_api_connection_endpoint(
                        connection_id, self.request
                    )
                finally:
                    deletion_finished.set()

            deletion_future = executor.submit(delete_profile)
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                    timeout=5,
                ))
            self.assertFalse(deletion_finished.is_set())
            self.assertIsNotNone(custom.get_custom_api_connection(connection_id))
            release.set()
            try:
                connect_future.result(timeout=5)
            except HTTPException as error:
                self.assertEqual(error.status_code, 409)
            deletion_future.result(timeout=5)
        self.assertTrue(deletion_finished.is_set())
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertIsNone(custom.get_custom_api_connection(connection_id))

        # Disconnect participates in the same gate while validation is paused.
        record = custom.create_custom_api_connection(self.payload(name="Disconnect race"))
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "old-session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        entered = threading.Event()
        release = threading.Event()
        disconnect_finished = threading.Event()

        def paused_disconnect_validation(*args, **kwargs):
            self.assertFalse(custom.LOCK._is_owned())
            entered.set()
            if not release.wait(5):
                raise AssertionError("validation barrier was not released")
            return "verified"

        with (
            patch.object(app, "validate_provider_key", side_effect=paused_disconnect_validation),
            patch.object(
                app, "read_saved_credential",
                return_value={"key": "old-keychain-key", "state": "verified"},
            ),
            patch.object(app, "delete_saved_credential") as delete_saved,
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            connect_future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "late-key"},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")

            def disconnect_profile():
                try:
                    return app.disconnect_provider(connection_id, self.request)
                finally:
                    disconnect_finished.set()

            disconnect_future = executor.submit(disconnect_profile)
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                    timeout=5,
                ))
            self.assertFalse(disconnect_finished.is_set())
            release.set()
            try:
                connect_future.result(timeout=5)
            except HTTPException as error:
                self.assertEqual(error.status_code, 409)
            disconnect_future.result(timeout=5)
        self.assertTrue(disconnect_finished.is_set())
        delete_saved.assert_called_once_with(connection_id)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_VALIDATION)


    def test_concurrent_credential_rotation_and_profile_deletion_never_orphan_or_dispatch(self):
        import threading
        from concurrent.futures import ThreadPoolExecutor

        connection_id = self.record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "credential-v1"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        generation_before = custom.PROFILE_GENERATIONS[connection_id]

        class FakeCompletions:
            def __init__(inner_self):
                inner_self.invocations = []

            def create(inner_self, **arguments):
                inner_self.invocations.append(arguments)
                return "must-not-dispatch"

        completions = FakeCompletions()
        fake_client = SimpleNamespace(
            chat=SimpleNamespace(completions=completions),
            with_options=lambda **_options: fake_client,
        )
        with patch.object(
            providers, "_custom_api_client_from_snapshot", return_value=fake_client
        ):
            old_snapshot = providers.get_custom_api_execution_snapshot(
                connection_id, "model-a"
            )
        guarded = providers.guard_custom_api_client(old_snapshot)

        stored_credentials = {}
        save_started = threading.Event()
        release_save = threading.Event()
        deletion_finished = threading.Event()

        def save_credential(provider, key, state):
            save_started.set()
            if not release_save.wait(5):
                raise AssertionError("credential replacement barrier was not released")
            stored_credentials[provider] = {"key": key, "state": state}

        def delete_credential(provider):
            stored_credentials.pop(provider, None)

        def delete_profile():
            try:
                return app.delete_custom_api_connection_endpoint(
                    connection_id, self.request
                )
            finally:
                deletion_finished.set()

        with (
            patch.object(app, "validate_provider_key", return_value="verified"),
            patch.object(app, "read_saved_credential", side_effect=lambda provider: stored_credentials.get(provider)),
            patch.object(app, "save_saved_credential", side_effect=save_credential),
            patch.object(app, "delete_saved_credential", side_effect=delete_credential),
            ThreadPoolExecutor(max_workers=3) as executor,
        ):
            rotation = executor.submit(
                app.connect_provider,
                connection_id,
                self.request,
                {"key": "credential-v2", "persist_key": True},
            )
            self.assertTrue(save_started.wait(5))
            deletion = executor.submit(delete_profile)
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_mutations == 1,
                    timeout=5,
                ))
            dispatch = executor.submit(
                guarded.chat.completions.create,
                model="model-a",
                messages=[{"role": "user", "content": "after rotation/deletion"}],
            )
            with custom._LIFECYCLE_CONDITION:
                self.assertTrue(custom._LIFECYCLE_CONDITION.wait_for(
                    lambda: custom._lifecycle_state(connection_id).waiting_executions == 1,
                    timeout=5,
                ))
            self.assertFalse(deletion_finished.is_set())
            self.assertFalse(rotation.done())
            self.assertFalse(dispatch.done())
            release_save.set()
            rotation.result(timeout=5)
            deletion.result(timeout=5)
            with self.assertRaises(providers.StaleProviderExecutionSnapshot):
                dispatch.result(timeout=5)

        self.assertTrue(deletion_finished.is_set())
        self.assertIsNone(custom.get_custom_api_connection(connection_id))
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_VALIDATION)
        self.assertNotIn(connection_id, stored_credentials)
        self.assertGreater(custom.PROFILE_GENERATIONS[connection_id], generation_before)
        self.assertEqual(completions.invocations, [])

    def test_same_origin_custom_connection_crud_routes_and_reject_cross_origin_mutations(self):
        def request(method, origin="http://127.0.0.1:8000", client="127.0.0.1"):
            return SimpleNamespace(
                method=method,
                client=SimpleNamespace(host=client),
                url=URL("http://127.0.0.1:8000"),
                headers={"origin": origin},
            )

        with (
            patch.object(app, "validate_provider_key", return_value="verified"),
            patch.object(app, "read_saved_credential", return_value=None),
            patch.object(app, "delete_saved_credential"),
        ):
            created = app.create_custom_api_connection_endpoint(
                request("POST"),
                {**self.payload(name="Route-created gateway"), "key": "route-test-key"},
            )
            self.assertTrue(custom.get_custom_api_connection(created["id"]))

            updated = app.update_custom_api_connection_endpoint(
                created["id"],
                request("PUT"),
                self.payload(name="Route-updated gateway"),
            )
            self.assertEqual(updated["name"], "Route-updated gateway")

            deleted = app.delete_custom_api_connection_endpoint(
                created["id"], request("DELETE")
            )
            self.assertTrue(deleted["deleted"])
            self.assertIsNone(custom.get_custom_api_connection(created["id"]))

        # Cross-origin POST and DELETE must be rejected before credentials or
        # registry state are touched; the existing PUT rejection is covered in
        # test_originless_get_and_custom_credential_races.
        before = {item["id"] for item in custom.list_custom_api_connections()}
        with patch.object(app, "validate_provider_key") as validate:
            with self.assertRaises(HTTPException) as raised:
                app.create_custom_api_connection_endpoint(
                    request("POST", "https://attacker.example"),
                    {**self.payload(name="Must not be created"), "key": "attacker-key"},
                )
        self.assertEqual(raised.exception.status_code, 403)
        validate.assert_not_called()
        self.assertEqual(
            {item["id"] for item in custom.list_custom_api_connections()},
            before,
        )

        with self.assertRaises(HTTPException) as raised:
            app.delete_custom_api_connection_endpoint(
                self.record["id"], request("DELETE", "https://attacker.example")
            )
        self.assertEqual(raised.exception.status_code, 403)
        self.assertIsNotNone(custom.get_custom_api_connection(self.record["id"]))


if __name__ == "__main__":
    unittest.main()

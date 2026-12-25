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
            providers.SESSION_PROVIDER_KEYS[connection_id] = "new-endpoint-key"
            providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
            release_config.set()
            future.result(timeout=5)

        self.assertEqual(
            sdk.call_args.kwargs["base_url"],
            "https://new-endpoint.example.net/v2",
        )
        self.assertEqual(sdk.call_args.kwargs["api_key"], "new-endpoint-key")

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

        # Endpoint replacement during paused remote authentication invalidates
        # the stale key before it can be saved.
        entered = threading.Event()
        release = threading.Event()
        def paused_validation(*args, **kwargs):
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
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "new-key"},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")
            app.update_custom_api_connection_endpoint(
                connection_id, self.request,
                self.payload(base_url="https://replacement.example.net/v2"),
            )
            release.set()
            with self.assertRaises(HTTPException) as raised:
                future.result(timeout=5)
        self.assertEqual(raised.exception.status_code, 409)
        save.assert_not_called()
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)

        # Deletion while validation is paused must leave no orphan credential.
        entered = threading.Event()
        release = threading.Event()
        def paused_delete_validation(*args, **kwargs):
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
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "orphan-key", "persist_key": True},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")
            app.delete_custom_api_connection_endpoint(connection_id, self.request)
            release.set()
            with self.assertRaises(HTTPException) as raised:
                future.result(timeout=5)
        self.assertEqual(raised.exception.status_code, 409)
        save.assert_not_called()
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertIsNone(custom.get_custom_api_connection(connection_id))

        # Disconnect invalidates an earlier connect and removes both stores.
        record = custom.create_custom_api_connection(self.payload(name="Disconnect race"))
        connection_id = record["id"]
        providers.SESSION_PROVIDER_KEYS[connection_id] = "old-session-key"
        providers.SESSION_PROVIDER_VALIDATION[connection_id] = "verified"
        entered = threading.Event()
        release = threading.Event()
        def paused_disconnect_validation(*args, **kwargs):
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
            ThreadPoolExecutor(max_workers=1) as executor,
        ):
            future = executor.submit(
                app.connect_provider, connection_id, self.request,
                {"key": "late-key"},
            )
            self.assertTrue(entered.wait(5), "credential validation did not start")
            app.disconnect_provider(connection_id, self.request)
            release.set()
            with self.assertRaises(HTTPException) as raised:
                future.result(timeout=5)
        self.assertEqual(raised.exception.status_code, 409)
        delete_saved.assert_called_once_with(connection_id)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_KEYS)
        self.assertNotIn(connection_id, providers.SESSION_PROVIDER_VALIDATION)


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

import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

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
        with custom.LOCK:
            providers.SESSION_PROVIDER_KEYS[self.connection_id] = "credential-v2"
            custom.PROFILE_GENERATIONS[self.connection_id] += 1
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
        mutation_acquired_lock = threading.Event()

        def blocked_client(endpoint, credential):
            self.client_arguments.append((endpoint, credential))
            client_started.set()
            if not release_client.wait(5):
                raise AssertionError("snapshot client barrier was not released")
            return SimpleNamespace(endpoint=endpoint, credential=credential)

        def mutate_profile():
            mutation_started.set()
            with custom.LOCK:
                mutation_acquired_lock.set()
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
            self.assertFalse(
                mutation_acquired_lock.wait(0.1),
                "profile mutation entered the lifecycle lock during snapshot construction",
            )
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


if __name__ == "__main__":
    unittest.main()

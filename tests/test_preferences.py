import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import preferences
import storage


class PreferencesTests(unittest.TestCase):

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(
            storage, "DB_PATH", Path(self.directory.name) / "agent.sqlite"
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        storage.init_db()

    def payload(self, verbosity="balanced", reasoning=None):
        return {
            "version": 2,
            "preferences": {
                "response_verbosity": verbosity,
                "reasoning_effort_by_model": reasoning or {},
            },
        }

    def test_defaults_are_stable_and_versioned(self):
        result = preferences.load_preferences()

        self.assertEqual(result["version"], 2)
        self.assertEqual(
            result["preferences"],
            {
                "response_verbosity": "balanced",
                "reasoning_effort_by_model": {},
            },
        )
        self.assertTrue(result["revision"])

    def test_preferences_persist_and_reset(self):
        initial = preferences.load_preferences()
        changed = preferences.save_preferences(
            self.payload("concise", {"meta:muse-ember-1.1": "low"}),
            initial["revision"],
        )

        self.assertEqual(
            changed["preferences"]["response_verbosity"],
            "concise",
        )
        self.assertEqual(
            changed["preferences"]["reasoning_effort_by_model"],
            {"meta:muse-ember-1.1": "low"},
        )
        restored = preferences.reset_preferences(changed["revision"])
        self.assertEqual(
            restored["preferences"],
            {
                "response_verbosity": "balanced",
                "reasoning_effort_by_model": {},
            },
        )

    def test_v1_preferences_migrate_without_losing_response_detail(self):
        migrated = preferences.validate_preferences({
            "version": 1,
            "preferences": {"response_verbosity": "detailed"},
        })
        self.assertEqual(migrated, self.payload("detailed"))

    def test_unknown_fields_and_values_are_rejected(self):
        with self.assertRaises(preferences.PreferencesError):
            preferences.validate_preferences({
                **self.payload(),
                "api_key": "secret",
            })
        with self.assertRaises(preferences.PreferencesError):
            preferences.validate_preferences(self.payload("verbose"))

    def test_invalid_reasoning_preference_entries_are_rejected(self):
        invalid = [
            {"meta:muse-ember-1.1": "unlimited"},
            {"meta:muse-ember-1.1": "unlimited"},
            {"bad key:muse-ember-1.1": "low"},
            {"meta:": "low"},
            {"meta:muse-ember-1.1": 2},
        ]
        for value in invalid:
            with self.subTest(value=value):
                with self.assertRaises(preferences.PreferencesError):
                    preferences.validate_preferences(self.payload(reasoning=value))

    def test_too_many_model_preferences_are_rejected(self):
        values = {
            f"meta:muse-ember-{index}": "low"
            for index in range(201)
        }
        with self.assertRaises(preferences.PreferencesError):
            preferences.validate_preferences(self.payload(reasoning=values))

    def test_stale_tab_cannot_overwrite_a_newer_preference(self):
        initial = preferences.load_preferences()
        preferences.save_preferences(
            self.payload("concise", {"meta:muse-ember-1.1": "high"}),
            initial["revision"],
        )

        with self.assertRaises(preferences.PreferencesConflict):
            preferences.save_preferences(
                self.payload("detailed"), initial["revision"]
            )

        self.assertEqual(
            preferences.load_preferences()["preferences"]["response_verbosity"],
            "concise",
        )


if __name__ == "__main__":
    unittest.main()

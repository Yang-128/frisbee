"""Offline security and API-contract tests for Gemini 4 Hydrogen Free Tier."""
import os
import json
import sqlite3
import threading
import tempfile
import multiprocessing
import time
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import unittest
import httpx
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gemini_hydrogen_free import (
    API_KEYS_LOOKUP, CLOUD_BILLING, GEMINI_MODELS, MODEL_ID, RESOURCE_MANAGER,
    GeminiHydrogenFreeAdapter, HydrogenFreeTierError, ProjectVerification,
    assert_safe_history, assert_safe_snapshot, assert_safe_text,
    safe_tool_result, verify_project, interaction_cursor_is_fresh,
)
import storage


def _dispatch_hydrogen_and_exit(database, event_id):
    storage.DB_PATH = database
    storage.dispatch_hydrogen_free_request(
        event_id, rpm_limit=100, input_tpm_limit=100, rpd_limit=100,
    )
    os._exit(0)


PROJECT_ID = "frisbee-hydrogen-free"
PROJECT_NUMBER = "123456789"
TOOLS = [{
    "type": "function",
    "function": {
        "name": "coding_search",
        "description": "Search the approved isolated source snapshot.",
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


def environment(now=None):
    current = now or datetime.now(timezone.utc)
    observed = (current - timedelta(minutes=5)).isoformat()
    expires = (current + timedelta(minutes=55)).isoformat()
    attestation = lambda category, claims: json.dumps({
        "schema_version": 1, "project_id": PROJECT_ID, "category": category,
        "observed_at": observed, "expires_at": expires,
        "evidence_ref": "Synthetic fixture review record",
        "operator_id": "fixture-operator", "operator_confirmation": True,
        "claims": claims,
    })
    return {
        "GEMINI_HYDROGEN_PROJECT_ID": PROJECT_ID,
        "FRISBEE_HYDROGEN_OPERATOR_ATTESTATION": attestation(
            "operator_age_professional_use",
            {"operator_at_least_18": True, "professional_business_use": True},
        ),
        "FRISBEE_HYDROGEN_API_CLIENT_AUDIENCE_ATTESTATION": attestation(
            "api_client_audience",
            {"not_directed_to_or_likely_accessed_by_under_18": True},
        ),
        "GEMINI_HYDROGEN_FREE_TIER_ATTESTATION": attestation(
            "ai_studio_free_tier", {"free_tier_confirmed": True},
        ),
        "GEMINI_HYDROGEN_PREPAY_ATTESTATION": attestation(
            "ai_studio_prepay", {"no_prepay_confirmed": True},
        ),
    }


_UNSET = object()


def project_get(*, billing=None, project=_UNSET, key_parent=None, models=None):
    def get(url, *, params=None, headers=None, **_kwargs):
        if url == API_KEYS_LOOKUP:
            return Response({
                "parent": key_parent or f"projects/{PROJECT_NUMBER}/locations/global",
                "name": f"projects/{PROJECT_NUMBER}/locations/global/keys/key-id",
            })
        if url == RESOURCE_MANAGER + PROJECT_NUMBER:
            return Response(project if project is not _UNSET else {
                "name": f"projects/{PROJECT_NUMBER}",
                "projectId": PROJECT_ID, "state": "ACTIVE",
            })
        if url == CLOUD_BILLING + PROJECT_ID + "/billingInfo":
            return Response(billing or {
                "projectId": PROJECT_ID, "billingEnabled": False,
                "billingAccountName": "",
            })
        if url == GEMINI_MODELS:
            return Response({"models": models if models is not None else [
                {"name": "models/gemini-4-hydrogen-001",
                 "baseModelId": MODEL_ID, "supportedGenerationMethods": ["generateContent"]}
            ]})
        raise AssertionError("Unexpected Google API endpoint: " + url)
    return get


def verified_fixture(now=None):
    """Return a real verifier result with an immutable synthetic evidence snapshot."""
    values = environment(now)
    with patch.dict(os.environ, values, clear=True):
        return verify_project(
            "fixture-key", access_token="read-only-fixture-token",
            http_get=project_get(), now=now,
        )


VERIFIED = verified_fixture()


def _quota_evidence(now, metric, *, expiry=None, value=17):
    return json.dumps({
        "schema_version": 1, "project_id": PROJECT_ID, "metric": metric,
        "value": value, "source": "ai_studio_dashboard",
        "observed_at": (now - timedelta(minutes=5)).isoformat(),
        "expires_at": (expiry or now + timedelta(minutes=55)).isoformat(),
        "evidence_ref": "Synthetic dashboard evidence",
        "operator_id": "fixture-operator", "operator_confirmation": True,
    })


def completed_interaction(identifier, *, status="completed", steps=None,
                          input_tokens=12, output_tokens=5, output_text="",
                          continuation_token=None, created=None):
    return SimpleNamespace(
        id=identifier, status=status,
        created=created or datetime.now(timezone.utc).isoformat(),
        steps=steps or [], output_text=output_text,
        continuation_token=continuation_token,
        usage=SimpleNamespace(
            total_input_tokens=input_tokens, total_output_tokens=output_tokens,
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
        event_type="interaction.status_update", interaction_id=interaction_id,
        status=status, continuation_token=continuation_token,
        event_id=event_id, usage=usage,
    )


def text_delta(value):
    return SimpleNamespace(
        event_type="step.delta", step_id="text-step",
        delta=SimpleNamespace(type="text", text=value),
    )


def adapter_for(client, *, previous_interaction_id=None, continuation_token=None,
                previous_interaction_created_at=None, public_source_verifier=None):
    verification = verified_fixture()
    return GeminiHydrogenFreeAdapter(
        "fixture-key", client=client,
        verifier=lambda _key: verification,
        initial_verification=verification,
        previous_interaction_id=previous_interaction_id,
        continuation_token=continuation_token,
        previous_interaction_created_at=previous_interaction_created_at,
        pace=lambda _seconds: None,
        public_source_verifier=public_source_verifier or (lambda: True),
    )


class GeminiHydrogenQuotaLedgerTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = os.path.join(self.directory.name, "quota.sqlite3")

    def tearDown(self):
        self.directory.cleanup()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def dispatch(self, event, **limits):
        storage.dispatch_hydrogen_free_request(event, **limits)

    def test_hydrogen_has_no_invented_static_quota(self):
        self.assertIsNone(storage.get_gemini_limits("gemini-4-hydrogen"))

    def test_legacy_quota_schema_migrates_atomically_without_losing_events(self):
        with self.connect() as db:
            db.execute("""
                CREATE TABLE hydrogen_free_quota_events (
                    event_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    input_tokens INTEGER,
                    estimated_input_tokens INTEGER,
                    created_at TEXT NOT NULL,
                    settled_at TEXT
                )
            """)
            db.execute("""
                INSERT INTO hydrogen_free_quota_events
                    (event_id, project_id, input_tokens, estimated_input_tokens,
                     created_at, settled_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (
                "a" * 32, "legacy-project", 14, 20,
                datetime.now(timezone.utc).isoformat(),
                datetime.now(timezone.utc).isoformat(),
            ))
            db.execute("""
                INSERT INTO hydrogen_free_quota_events
                    (event_id, project_id, input_tokens, estimated_input_tokens,
                     created_at, settled_at)
                VALUES (?, ?, NULL, ?, ?, NULL)
            """, (
                "b" * 32, "legacy-project", 20,
                datetime.now(timezone.utc).isoformat(),
            ))

        with patch("storage.connect", self.connect):
            storage.init_hydrogen_free_quota_schema()
            storage.init_hydrogen_free_quota_schema()

        with self.connect() as db:
            rows = {
                row["event_id"]: dict(row)
                for row in db.execute(
                    "SELECT * FROM hydrogen_free_quota_events ORDER BY event_id"
                )
            }
            columns = {row["name"] for row in db.execute(
                "PRAGMA table_info(hydrogen_free_quota_events)"
            )}
            indexes = {row["name"] for row in db.execute(
                "PRAGMA index_list(hydrogen_free_quota_events)"
            )}
            version = db.execute(
                "SELECT version FROM hydrogen_free_quota_schema_version WHERE singleton=1"
            ).fetchone()["version"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows["a" * 32]["reservation_status"], "settled")
        # A legacy pending row has no durable dispatch marker and may have
        # been charged before the old process crashed: never trust its estimate.
        self.assertEqual(rows["b" * 32]["reservation_status"], "unknown")
        self.assertEqual(rows["b" * 32]["dispatch_started_at"],
                         rows["b" * 32]["created_at"])
        self.assertTrue({
            "model_id", "estimated_input_tokens", "settled_at",
            "dispatch_started_at", "reservation_status",
        }.issubset(columns))
        self.assertIn("idx_hydrogen_free_quota_project_time", indexes)
        self.assertIn("idx_hydrogen_free_quota_project_state", indexes)
        self.assertEqual(version, storage.HYDROGEN_QUOTA_SCHEMA_VERSION)

        with patch("storage.connect", self.connect):
            with self.assertRaisesRegex(ValueError, "usage is unknown"):
                storage.reserve_hydrogen_free_request(
                    "legacy-project", estimated_input_tokens=76,
                    rpm_limit=100, input_tpm_limit=100,
                )

    def test_partial_failed_migration_rolls_back_schema_changes(self):
        with self.connect() as db:
            db.execute("""
                CREATE TABLE hydrogen_free_quota_events (
                    event_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    input_tokens INTEGER
                )
            """)
        with patch("storage.connect", self.connect):
            with self.assertRaisesRegex(RuntimeError, "missing required columns"):
                storage.init_hydrogen_free_quota_schema()
        with self.connect() as db:
            columns = {row["name"] for row in db.execute(
                "PRAGMA table_info(hydrogen_free_quota_events)"
            )}
            meta_exists = db.execute("""
                SELECT 1 FROM sqlite_master
                 WHERE type='table' AND name='hydrogen_free_quota_schema_version'
            """).fetchone()
        self.assertEqual(columns, {"event_id", "project_id", "input_tokens"})
        self.assertIsNone(meta_exists)

    def test_concurrent_first_use_migrations_are_serialized_across_connections(self):
        def initialize(_):
            storage.init_hydrogen_free_quota_schema()
            return True
        with patch("storage.connect", self.connect):
            with ThreadPoolExecutor(max_workers=8) as executor:
                self.assertEqual(list(executor.map(initialize, range(8))), [True] * 8)
            barrier = threading.Barrier(2)
            def reserve(_):
                barrier.wait()
                try:
                    return storage.reserve_hydrogen_free_request(
                        PROJECT_ID, estimated_input_tokens=20, rpm_limit=1,
                        input_tpm_limit=100,
                    )
                except ValueError:
                    return None
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(reserve, range(2)))
        self.assertEqual(sum(item is not None for item in results), 1)
        with self.connect() as db:
            self.assertEqual(db.execute(
                "SELECT COUNT(*) FROM hydrogen_free_quota_events"
            ).fetchone()[0], 1)

    def test_process_exit_after_dispatch_keeps_persistent_unknown_reservation(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100, rpd_limit=100,
            )
        process = multiprocessing.get_context("fork").Process(
            target=_dispatch_hydrogen_and_exit, args=(self.database, event),
        )
        process.start()
        process.join(timeout=10)
        self.assertFalse(process.is_alive())
        self.assertEqual(process.exitcode, 0)
        # The child exits without settlement. The new process sees a durable
        # dispatched row, not a live reservation whose estimate is trusted.
        with patch("storage.connect", self.connect):
            with self.assertRaisesRegex(ValueError, "usage is unknown"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=76, rpm_limit=100,
                    input_tpm_limit=100,
                )

    def test_stale_pre_dispatch_reservation_is_retired_and_cannot_dispatch(self):
        start = datetime(2026, 1, 4, 12, 0, 0, tzinfo=timezone.utc)
        expired = start + timedelta(minutes=11)
        with (
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", side_effect=[start, expired]),
        ):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100,
            )
            with self.assertRaisesRegex(ValueError, "expired before provider dispatch"):
                storage.dispatch_hydrogen_free_request(
                    event, rpm_limit=100, input_tpm_limit=100,
                )
        # A later reservation safely reclaims a row that never crossed the
        # durable dispatch boundary. The stale row cannot be dispatched.
        with (
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", return_value=expired + timedelta(seconds=1)),
        ):
            replacement = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100,
            )
        self.assertNotEqual(event, replacement)
        with self.connect() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM hydrogen_free_quota_events WHERE event_id=?",
                (event,),
            ).fetchone())

    def test_pre_dispatch_reservation_can_still_be_released(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100,
            )
            storage.release_hydrogen_free_request(event)
            next_event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100,
            )
            self.assertNotEqual(event, next_event)

    def test_dispatch_timestamp_not_preflight_timestamp_controls_rolling_window(self):
        start = datetime(2026, 1, 2, 12, 0, 0, tzinfo=timezone.utc)
        dispatch_at = start + timedelta(seconds=65)
        next_at = dispatch_at + timedelta(seconds=59)
        with (
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", side_effect=[start, dispatch_at, next_at]),
        ):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=1,
                input_tpm_limit=100,
            )
            storage.dispatch_hydrogen_free_request(event, rpm_limit=1,
                                                    input_tpm_limit=100)
            with self.connect() as db:
                created_at = db.execute(
                    "SELECT created_at FROM hydrogen_free_quota_events WHERE event_id=?",
                    (event,),
                ).fetchone()["created_at"]
            self.assertEqual(created_at, dispatch_at.isoformat())
            # The earlier reservation time is already >2 minutes old, but the
            # actual provider dispatch was only 59 seconds ago.
            with self.assertRaisesRegex(ValueError, "RPM"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=1, rpm_limit=1,
                    input_tpm_limit=100,
                )

    def test_dispatch_after_pacific_midnight_is_attributed_to_new_quota_day(self):
        before_midnight = datetime(2026, 12, 16, 7, 59, 30, tzinfo=timezone.utc)
        after_midnight = datetime(2026, 12, 16, 8, 0, 10, tzinfo=timezone.utc)
        with (
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", side_effect=[
                before_midnight, after_midnight, after_midnight + timedelta(seconds=1),
            ]),
        ):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100, rpd_limit=1,
            )
            storage.dispatch_hydrogen_free_request(
                event, rpm_limit=100, input_tpm_limit=100, rpd_limit=1,
            )
            with self.connect() as db:
                row = db.execute(
                    "SELECT created_at FROM hydrogen_free_quota_events WHERE event_id=?",
                    (event,),
                ).fetchone()
            dispatch_time = datetime.fromisoformat(row["created_at"])
            self.assertEqual(
                dispatch_time.astimezone(ZoneInfo("America/Los_Angeles")).date().isoformat(),
                "2026-12-16",
            )
            with self.assertRaisesRegex(ValueError, "RPD"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=1, rpm_limit=100,
                    input_tpm_limit=100, rpd_limit=1,
                )

    def test_writer_lock_delay_is_included_before_reservation_clock_capture(self):
        with patch("storage.connect", self.connect):
            storage.init_hydrogen_free_quota_schema()
        writer = self.connect()
        writer.execute("BEGIN IMMEDIATE")
        captured = datetime(2026, 1, 3, 12, 0, 0, tzinfo=timezone.utc)
        clock = Mock(return_value=captured)
        with patch("storage.connect", self.connect), patch("storage._utc_datetime", clock):
            with ThreadPoolExecutor(max_workers=1) as executor:
                future = executor.submit(
                    storage.reserve_hydrogen_free_request,
                    PROJECT_ID, estimated_input_tokens=10,
                    rpm_limit=10, input_tpm_limit=100,
                )
                time.sleep(0.1)
                self.assertFalse(clock.called)
                writer.commit()
                event = future.result(timeout=10)
        writer.close()
        with self.connect() as db:
            row = db.execute(
                "SELECT created_at FROM hydrogen_free_quota_events WHERE event_id=?",
                (event,),
            ).fetchone()
        self.assertEqual(row["created_at"], captured.isoformat())

    def test_unknown_usage_can_be_resolved_once_by_later_authoritative_settlement(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20, rpm_limit=100,
                input_tpm_limit=100,
            )
            self.dispatch(event, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(event, None)
            with self.assertRaisesRegex(ValueError, "usage is unknown"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=1, rpm_limit=100,
                    input_tpm_limit=100,
                )
            storage.settle_hydrogen_free_request(event, 25)
            allowed = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=75, rpm_limit=100,
                input_tpm_limit=100,
            )
            with self.assertRaisesRegex(ValueError, "budget would be exceeded"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=76, rpm_limit=100,
                    input_tpm_limit=100,
                )
            with self.assertRaisesRegex(ValueError, "already settled"):
                storage.settle_hydrogen_free_request(event, 25)

    def test_quota_ledger_rejects_non_hydrogen_model_ids(self):
        with patch("storage.connect", self.connect):
            with self.assertRaisesRegex(ValueError, "canonical Gemini 4 Hydrogen"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, model_id="gemini-4-carbon",
                )

    def test_project_scoped_rpm_and_rpd_limits_are_atomic(self):
        with patch("storage.connect", self.connect):
            first = storage.reserve_hydrogen_free_request(
                PROJECT_ID, rpm_limit=1, rpd_limit=10,
            )
            with self.assertRaisesRegex(ValueError, "RPM"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, rpm_limit=1, rpd_limit=10,
                )
            other = storage.reserve_hydrogen_free_request(
                "another-project", rpm_limit=1, rpd_limit=1,
            )
            self.dispatch(first, rpm_limit=1, rpd_limit=10)
            self.dispatch(other, rpm_limit=1, rpd_limit=1)
            storage.settle_hydrogen_free_request(first, 0)
            storage.settle_hydrogen_free_request(other, 0)
            with self.assertRaisesRegex(ValueError, "RPD"):
                storage.reserve_hydrogen_free_request(
                    "another-project", rpm_limit=2, rpd_limit=1,
                )

    def test_unknown_rpm_uses_atomic_project_scoped_rolling_minute_pacing(self):
        with patch("storage.connect", self.connect):
            first = storage.reserve_hydrogen_free_request(PROJECT_ID)
            self.dispatch(first)
            storage.settle_hydrogen_free_request(first, 0)
            with self.assertRaisesRegex(ValueError, "unknown-RPM"):
                storage.reserve_hydrogen_free_request(PROJECT_ID)

            # The local conservative pace is per Cloud project, not global.
            other = storage.reserve_hydrogen_free_request("another-project")
            self.dispatch(other)
            storage.settle_hydrogen_free_request(other, 0)

            # Once the rolling one-minute window has elapsed, the project
            # can reserve again without inventing a provider quota.
            with self.connect() as db:
                db.execute(
                    "UPDATE hydrogen_free_quota_events SET created_at = ? WHERE event_id = ?",
                    ("2000-01-01T00:00:00+00:00", first),
                )
            next_event = storage.reserve_hydrogen_free_request(PROJECT_ID)
            self.dispatch(next_event)
            storage.settle_hydrogen_free_request(next_event, 0)

    def test_unknown_rpm_reservation_is_atomic_across_concurrent_runs(self):
        barrier = threading.Barrier(2)

        def reserve():
            barrier.wait()
            try:
                return ("reserved", storage.reserve_hydrogen_free_request(PROJECT_ID))
            except ValueError as error:
                return ("blocked", str(error))

        with patch("storage.connect", self.connect):
            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _index: reserve(), range(2)))

        self.assertEqual(sum(result[0] == "reserved" for result in results), 1)
        blocked = [result[1] for result in results if result[0] == "blocked"]
        self.assertEqual(len(blocked), 1)
        self.assertIn("unknown-RPM", blocked[0])

    def test_unknown_provider_usage_blocks_known_tpm_budget_and_settles_once(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=20,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(event, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(event, None)
            with self.assertRaisesRegex(ValueError, "unknown"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=20,
                    rpm_limit=100, input_tpm_limit=100,
                )
            with self.assertRaisesRegex(ValueError, "already settled"):
                storage.settle_hydrogen_free_request(event, None)
            storage.settle_hydrogen_free_request(event, 25)
            resolved = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=75,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.assertIsInstance(resolved, str)

    def test_provider_reported_input_usage_is_counted_against_tpm(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=80,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(event, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(event, 60)
            next_event = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=40,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(next_event, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(next_event, 40)
            with self.assertRaisesRegex(ValueError, "TPM"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=1,
                    rpm_limit=100, input_tpm_limit=100,
                )


class GeminiHydrogenFreeSecurityTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = os.path.join(self.directory.name, "quota.sqlite3")
        self.dispatch_real = storage.dispatch_hydrogen_free_request
        self.dispatch_mock = patch("storage.dispatch_hydrogen_free_request")
        self.dispatch_mock.start()
        self.addCleanup(self.dispatch_mock.stop)

    def dispatch(self, event, **limits):
        return self.dispatch_real(event, **limits)

    def tearDown(self):
        self.directory.cleanup()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def test_verified_api_key_project_and_unlinked_billing_are_required(self):
        with patch.dict(os.environ, environment(), clear=True):
            result = verify_project(
                "fixture-key", access_token="read-only-cloud-token",
                http_get=project_get(),
            )
        self.assertEqual(result.project_id, PROJECT_ID)
        self.assertEqual(result.project_number, PROJECT_NUMBER)
        self.assertTrue(result.model_available)
        self.assertFalse(result.billing_enabled)
        self.assertTrue(result.free_tier_operator_confirmed)
        self.assertEqual(result.quota["source"], "unknown")
        self.assertEqual(
            {metric: result.quota["metrics"][metric]["status"]
             for metric in ("rpm", "input_tpm", "rpd")},
            {"rpm": "unknown", "input_tpm": "unknown", "rpd": "unknown"},
        )

    def test_attestation_and_quota_expiry_during_google_verification_are_rejected(self):
        start = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
        cases = (
            ("attestation", "FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"),
            ("quota", "GEMINI_HYDROGEN_RPM_EVIDENCE"),
        )
        for label, env_name in cases:
            values = environment(start)
            if label == "attestation":
                evidence = json.loads(values[env_name])
                evidence["expires_at"] = (start + timedelta(seconds=1)).isoformat()
                values[env_name] = json.dumps(evidence)
            else:
                values[env_name] = _quota_evidence(
                    start, "rpm", expiry=start + timedelta(seconds=1),
                )
            clock_values = iter((start, start + timedelta(seconds=2)))
            with self.subTest(evidence=label), patch.dict(os.environ, values, clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project(
                        "fixture-key", access_token="token", http_get=project_get(),
                        clock=lambda: next(clock_values),
                    )

    def test_evidence_mutation_during_google_verification_is_rejected(self):
        start = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
        values = environment(start)
        raw_get = project_get()
        calls = []

        def mutate_during_lookup(url, **kwargs):
            calls.append(url)
            response = raw_get(url, **kwargs)
            if url == API_KEYS_LOOKUP:
                evidence = json.loads(os.environ["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"])
                evidence["evidence_ref"] = "Changed while Google verification was in flight"
                os.environ["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"] = json.dumps(evidence)
            return response

        with patch.dict(os.environ, values, clear=True):
            with self.assertRaisesRegex(HydrogenFreeTierError, "changed during verification"):
                verify_project(
                    "fixture-key", access_token="token",
                    http_get=mutate_during_lookup, now=start,
                )
        self.assertEqual(calls, [API_KEYS_LOOKUP])

    def test_exact_expiry_boundary_and_excessive_quota_lifetime_are_rejected(self):
        now = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
        exact = environment(now)
        operator = json.loads(exact["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"])
        operator["expires_at"] = now.isoformat()
        exact["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"] = json.dumps(operator)
        with patch.dict(os.environ, exact, clear=True):
            with self.assertRaises(HydrogenFreeTierError):
                verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)

        excessive = environment(now)
        quota = json.loads(_quota_evidence(now, "rpm"))
        quota["observed_at"] = (now - timedelta(minutes=40)).isoformat()
        quota["expires_at"] = (now + timedelta(minutes=21)).isoformat()
        excessive["GEMINI_HYDROGEN_RPM_EVIDENCE"] = json.dumps(quota)
        with patch.dict(os.environ, excessive, clear=True):
            with self.assertRaisesRegex(HydrogenFreeTierError, "one hour"):
                verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)

    def test_google_verification_completes_before_sqlite_reservation_and_valid_dispatch(self):
        now = datetime.now(timezone.utc)
        values = environment(now)
        events = []
        raw_get = project_get()

        def verification_get(url, **kwargs):
            # A second connection can take the writer lock during every mocked
            # Google request. This would fail if verification ran in the ledger transaction.
            probe = sqlite3.connect(self.database, timeout=0)
            try:
                probe.execute("BEGIN IMMEDIATE")
                probe.rollback()
            finally:
                probe.close()
            events.append("google")
            return raw_get(url, **kwargs)

        with patch.dict(os.environ, values, clear=True):
            initial = verify_project(
                "fixture-key", access_token="token", http_get=verification_get, now=now,
            )
            sdk = SimpleNamespace(interactions=SimpleNamespace(
                create=Mock(side_effect=lambda **_kwargs: (
                    events.append("provider"),
                    [stream_event(completed_interaction("verified-dispatch", output_text="ok"))],
                )[1])
            ))
            raw_reserve = storage.reserve_hydrogen_free_request

            def reserve(*args, **kwargs):
                events.append("reserve")
                return raw_reserve(*args, **kwargs)

            def dispatch(*args, **kwargs):
                events.append("dispatch")
                return self.dispatch_real(*args, **kwargs)

            adapter = GeminiHydrogenFreeAdapter(
                "fixture-key", client=sdk,
                verifier=lambda _key: verify_project(
                    "fixture-key", access_token="token",
                    http_get=verification_get, now=now,
                ),
                initial_verification=initial, pace=lambda _seconds: None,
                public_source_verifier=lambda: True,
            )
            with (
                patch("storage.connect", self.connect),
                patch("storage.reserve_hydrogen_free_request", side_effect=reserve),
                patch("storage.dispatch_hydrogen_free_request", side_effect=dispatch),
            ):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Valid evidence must dispatch."},
                ], TOOLS)

        self.assertEqual(events, ["google"] * 4 + ["google"] * 4 + ["reserve", "dispatch", "provider"])
        self.assertEqual(sdk.interactions.create.call_count, 1)
        with self.connect() as db:
            rows = db.execute(
                "SELECT reservation_status, evidence_fingerprint, evidence_expires_at "
                "FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reservation_status"], "settled")
        self.assertEqual(len(rows[0]["evidence_fingerprint"]), 64)
        self.assertIsNotNone(rows[0]["evidence_expires_at"])

    def test_evidence_mutated_while_waiting_for_sqlite_writer_lock_releases_reservation(self):
        now = datetime.now(timezone.utc)
        values = environment(now)
        values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = _quota_evidence(
            now, "rpm", value=20,
        )
        with patch.dict(os.environ, values, clear=True):
            verification = verify_project(
                "fixture-key", access_token="token", http_get=project_get(), now=now,
            )
        snapshot_env = dict(verification.evidence_snapshot.environment)
        reserved = threading.Event()
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        dispatch_entered = threading.Event()
        event_ids = []
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[
            stream_event(completed_interaction("must-not-dispatch"))
        ])))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=lambda _key: verification,
            initial_verification=verification, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        raw_reserve = storage.reserve_hydrogen_free_request

        def reserve(*args, **kwargs):
            event_id = raw_reserve(*args, **kwargs)
            event_ids.append(event_id)
            reserved.set()
            if not lock_acquired.wait(5):
                raise AssertionError("Writer lock holder did not acquire the SQLite lock.")
            return event_id

        def hold_writer():
            if not reserved.wait(5):
                return
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                lock_acquired.set()
                if not release_lock.wait(5):
                    raise AssertionError("Test did not release the SQLite writer lock.")

        def dispatch(*args, **kwargs):
            dispatch_entered.set()
            return self.dispatch_real(*args, **kwargs)

        holder = threading.Thread(target=hold_writer)
        holder.start()
        try:
            with (
                patch.dict(os.environ, snapshot_env, clear=True),
                patch("storage.connect", self.connect),
                patch("storage.reserve_hydrogen_free_request", side_effect=reserve),
                patch("storage.dispatch_hydrogen_free_request", side_effect=dispatch),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                future = executor.submit(adapter.create, MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Evidence will change during lock wait."},
                ], TOOLS)
                self.assertTrue(dispatch_entered.wait(5))
                changed = json.loads(os.environ["GEMINI_HYDROGEN_RPM_EVIDENCE"])
                changed["value"] = 21
                os.environ["GEMINI_HYDROGEN_RPM_EVIDENCE"] = json.dumps(changed)
                release_lock.set()
                with self.assertRaisesRegex(HydrogenFreeTierError, "changed before dispatch"):
                    future.result(timeout=5)
        finally:
            release_lock.set()
            holder.join(timeout=5)

        self.assertFalse(holder.is_alive())
        self.assertEqual(len(event_ids), 1)
        sdk.interactions.create.assert_not_called()
        with self.connect() as db:
            rows = db.execute(
                "SELECT reservation_status FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(rows, [])

    def test_evidence_mutation_during_dispatch_update_rolls_back_marker_before_commit(self):
        verification = verified_fixture()
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[
            stream_event(completed_interaction("must-not-dispatch"))
        ])))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=lambda _key: verification,
            initial_verification=verification, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        mutated = threading.Event()
        real_connect = self.connect

        class MutatingConnection:
            def __init__(self):
                self.db = real_connect()

            def __enter__(self):
                self.db.__enter__()
                return self

            def __exit__(self, *args):
                return self.db.__exit__(*args)

            def __getattr__(self, name):
                return getattr(self.db, name)

            def execute(self, sql, params=()):
                result = self.db.execute(sql, params)
                normalized = " ".join(sql.lower().split())
                if ("update hydrogen_free_quota_events" in normalized
                        and "set reservation_status = 'dispatched'" in normalized):
                    evidence = json.loads(os.environ["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"])
                    evidence["evidence_ref"] = "Changed during dispatch SQL update"
                    os.environ["FRISBEE_HYDROGEN_OPERATOR_ATTESTATION"] = json.dumps(evidence)
                    mutated.set()
                return result

        with (
            patch.dict(os.environ, dict(verification.evidence_snapshot.environment), clear=True),
            patch("storage.connect", MutatingConnection),
            patch("storage.dispatch_hydrogen_free_request", self.dispatch_real),
        ):
            with self.assertRaisesRegex(HydrogenFreeTierError, "changed before dispatch"):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Mutate evidence before the dispatch transaction commits."},
                ], TOOLS)

        self.assertTrue(mutated.is_set())
        sdk.interactions.create.assert_not_called()
        with real_connect() as db:
            rows = db.execute(
                "SELECT reservation_status FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(rows, [])

    def test_evidence_expiring_after_writer_lock_wait_blocks_second_continuation_hop(self):
        start = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
        expiry = start + timedelta(seconds=3)
        values = environment(start)
        # The four operator attestations remain valid; the independently
        # configured RPM observation alone expires at the dispatch boundary.
        # A configured RPM value allows the second request inside the same
        # rolling minute while remaining independently time-bounded.
        values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = _quota_evidence(
            start, "rpm", expiry=expiry, value=20,
        )
        with patch.dict(os.environ, values, clear=True):
            first_verification = verify_project(
                "fixture-key", access_token="token", http_get=project_get(), now=start,
            )
            second_verification = verify_project(
                "fixture-key", access_token="token", http_get=project_get(),
                now=start + timedelta(seconds=1),
            )

        verifier = Mock(side_effect=[first_verification, second_verification])
        first_interaction = completed_interaction(
            "first-hop", status="requires_continuation", input_tokens=8,
            output_tokens=2, continuation_token="first-hop-cursor",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[
            stream_event(first_interaction)
        ])))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=verifier,
            initial_verification=first_verification, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        second_reserved = threading.Event()
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        second_dispatch_entered = threading.Event()
        reservation_ids = []
        reserve_calls = 0
        dispatch_calls = 0
        raw_reserve = storage.reserve_hydrogen_free_request

        def reserve(*args, **kwargs):
            nonlocal reserve_calls
            event_id = raw_reserve(*args, **kwargs)
            reserve_calls += 1
            reservation_ids.append(event_id)
            if reserve_calls == 2:
                second_reserved.set()
                if not lock_acquired.wait(5):
                    raise AssertionError("Second-hop lock was not acquired.")
            return event_id

        def hold_writer():
            if not second_reserved.wait(5):
                return
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                lock_acquired.set()
                if not release_lock.wait(5):
                    raise AssertionError("Test did not release the second-hop writer lock.")

        def dispatch(*args, **kwargs):
            nonlocal dispatch_calls
            dispatch_calls += 1
            if dispatch_calls == 2:
                second_dispatch_entered.set()
            return self.dispatch_real(*args, **kwargs)

        clock_values = iter((
            start, start + timedelta(milliseconds=100),
            start + timedelta(milliseconds=200), start + timedelta(seconds=1), expiry,
        ))
        holder = threading.Thread(target=hold_writer)
        holder.start()
        try:
            with (
                patch.dict(os.environ, values, clear=True),
                patch("storage.connect", self.connect),
                patch("storage._utc_datetime", side_effect=lambda: next(clock_values)),
                patch("storage.reserve_hydrogen_free_request", side_effect=reserve),
                patch("storage.dispatch_hydrogen_free_request", side_effect=dispatch),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                future = executor.submit(adapter.create, MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "The second hop must independently revalidate."},
                ], TOOLS)
                self.assertTrue(second_dispatch_entered.wait(5))
                release_lock.set()
                with self.assertRaisesRegex(HydrogenFreeTierError, "expired"):
                    future.result(timeout=5)
        finally:
            release_lock.set()
            holder.join(timeout=5)

        self.assertFalse(holder.is_alive())
        self.assertEqual(sdk.interactions.create.call_count, 1)
        self.assertEqual(reserve_calls, 2)
        with self.connect() as db:
            rows = db.execute(
                "SELECT event_id, reservation_status FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event_id"], reservation_ids[0])
        self.assertEqual(rows[0]["reservation_status"], "settled")

    def test_provider_error_after_durable_dispatch_keeps_unknown_reservation(self):
        verification = verified_fixture()
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[
            SimpleNamespace(
                event_type="error",
                error=SimpleNamespace(code=429, message="fixture quota response"),
            )
        ])))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=lambda _key: verification,
            initial_verification=verification, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        with (
            patch.dict(os.environ, dict(verification.evidence_snapshot.environment), clear=True),
            patch("storage.connect", self.connect),
            patch("storage.dispatch_hydrogen_free_request", self.dispatch_real),
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Provider error occurs after dispatch."},
                ], TOOLS)
        self.assertEqual(sdk.interactions.create.call_count, 1)
        with self.connect() as db:
            rows = db.execute(
                "SELECT reservation_status, input_tokens, dispatch_started_at "
                "FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reservation_status"], "unknown")
        self.assertIsNone(rows[0]["input_tokens"])
        self.assertIsNotNone(rows[0]["dispatch_started_at"])

    def test_empty_or_invalid_key_fails_before_any_cloud_lookup(self):
        with patch.dict(os.environ, environment(), clear=False):
            with self.assertRaisesRegex(HydrogenFreeTierError, "API key"):
                verify_project("", access_token="token", http_get=Mock())

    def test_missing_free_tier_attestation_fails_closed(self):
        for env_name in (
            "FRISBEE_HYDROGEN_OPERATOR_ATTESTATION",
            "FRISBEE_HYDROGEN_API_CLIENT_AUDIENCE_ATTESTATION",
            "GEMINI_HYDROGEN_FREE_TIER_ATTESTATION",
            "GEMINI_HYDROGEN_PREPAY_ATTESTATION",
        ):
            values = environment()
            values.pop(env_name)
            with self.subTest(missing=env_name), patch.dict(os.environ, values, clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project("fixture-key", access_token="token", http_get=Mock())

    def test_missing_no_prepayment_attestation_fails_closed(self):
        values = environment()
        bad = json.loads(values["GEMINI_HYDROGEN_PREPAY_ATTESTATION"])
        bad["category"] = "ai_studio_free_tier"
        values["GEMINI_HYDROGEN_PREPAY_ATTESTATION"] = json.dumps(bad)
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(HydrogenFreeTierError):
                verify_project("fixture-key", access_token="token", http_get=Mock())
        mutations = (
            lambda item: item.pop("operator_confirmation"),
            lambda item: item.pop("evidence_ref"),
            lambda item: item.update(project_id="another-project"),
            lambda item: item["claims"].update(no_prepay_confirmed=False),
            lambda item: item.update(observed_at="malformed-time"),
            lambda item: item.update(observed_at=(datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()),
            lambda item: item.update(observed_at=(datetime.now(timezone.utc) - timedelta(days=2)).isoformat()),
        )
        for mutate in mutations:
            values = environment()
            bad = json.loads(values["GEMINI_HYDROGEN_PREPAY_ATTESTATION"])
            mutate(bad)
            values["GEMINI_HYDROGEN_PREPAY_ATTESTATION"] = json.dumps(bad)
            with patch.dict(os.environ, values, clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project("fixture-key", access_token="token", http_get=Mock())
        # Expiry is checked independently for every category; no other record can substitute.
        for env_name in (
            "FRISBEE_HYDROGEN_OPERATOR_ATTESTATION",
            "FRISBEE_HYDROGEN_API_CLIENT_AUDIENCE_ATTESTATION",
            "GEMINI_HYDROGEN_FREE_TIER_ATTESTATION",
            "GEMINI_HYDROGEN_PREPAY_ATTESTATION",
        ):
            values = environment()
            expired = json.loads(values[env_name])
            expired["observed_at"] = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
            expired["expires_at"] = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
            values[env_name] = json.dumps(expired)
            with self.subTest(expired=env_name), patch.dict(os.environ, values, clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project("fixture-key", access_token="token", http_get=Mock())

    def test_wrong_or_inactive_cloud_project_fails_closed(self):
        invalid_projects = (
            {"name": f"projects/{int(PROJECT_NUMBER) + 1}", "projectId": PROJECT_ID, "state": "ACTIVE"},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": "another-project", "state": "ACTIVE"},
            {"projectId": PROJECT_ID, "state": "ACTIVE"},
            {"name": f"projects/{PROJECT_NUMBER}", "state": "ACTIVE"},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": PROJECT_ID},
            {"name": 123, "projectId": PROJECT_ID, "state": "ACTIVE"},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": 123, "state": "ACTIVE"},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": PROJECT_ID, "state": 1},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": PROJECT_ID, "state": "DELETE_REQUESTED"},
            {"name": f"projects/{PROJECT_NUMBER}", "projectId": PROJECT_ID, "state": "UNKNOWN"},
            [],
            "unexpected response",
            None,
            {"projectId": PROJECT_ID, "projectNumber": PROJECT_NUMBER, "lifecycleState": "ACTIVE"},
        )
        for invalid in invalid_projects:
            with self.subTest(project=invalid), patch.dict(os.environ, environment(), clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project(
                        "fixture-key", access_token="token",
                        http_get=project_get(project=invalid),
                    )
        # Permission failures, malformed bodies, and unexpected transport errors are
        # sanitized; neither an API key nor a transport exception reaches the caller.
        secret = "fixture-raw-api-key-never-return-or-log"
        class BadResponse:
            def __init__(self, error): self.error = error
            def raise_for_status(self): raise self.error
            def json(self): raise ValueError("malformed response")
        def denied_get(url, **_kwargs):
            if url == API_KEYS_LOOKUP:
                return BadResponse(httpx.HTTPStatusError(
                    secret, request=httpx.Request("GET", url),
                    response=httpx.Response(403, request=httpx.Request("GET", url)),
                ))
            raise AssertionError("LookupKey must fail first")
        with patch.dict(os.environ, environment(), clear=True):
            with self.assertRaises(HydrogenFreeTierError) as denied:
                verify_project(secret, access_token="token", http_get=denied_get)
        self.assertNotIn(secret, str(denied.exception))
        def malformed_get(url, **_kwargs):
            if url == API_KEYS_LOOKUP:
                return BadResponse(None)
            raise AssertionError("LookupKey JSON must fail first")
        with patch.dict(os.environ, environment(), clear=True):
            with self.assertRaises(HydrogenFreeTierError) as malformed:
                verify_project(secret, access_token="token", http_get=malformed_get)
        self.assertNotIn(secret, str(malformed.exception))
        def timeout_get(url, **_kwargs):
            raise httpx.TimeoutException("transport raised for " + secret)
        with patch.dict(os.environ, environment(), clear=True):
            with self.assertRaises(HydrogenFreeTierError) as timeout:
                verify_project(secret, access_token="token", http_get=timeout_get)
        self.assertNotIn(secret, str(timeout.exception))
        def unexpected_get(url, **_kwargs):
            raise RuntimeError("unexpected transport response contained " + secret)
        with patch.dict(os.environ, environment(), clear=True):
            with self.assertRaises(HydrogenFreeTierError) as unexpected:
                verify_project(secret, access_token="token", http_get=unexpected_get)
        self.assertNotIn(secret, str(unexpected.exception))

    def test_resource_manager_permission_denial_timeout_and_malformed_json_fail_closed(self):
        normal_get = project_get()
        secret = "fixture-raw-api-key-never-return-or-log"

        class DeniedProjectResponse:
            def raise_for_status(self):
                request = httpx.Request("GET", RESOURCE_MANAGER + PROJECT_NUMBER)
                response = httpx.Response(403, request=request)
                raise httpx.HTTPStatusError(secret, request=request, response=response)

            def json(self):
                raise AssertionError("Permission-denied body must not be parsed.")

        class MalformedProjectResponse(Response):
            def json(self):
                raise ValueError("Malformed project JSON included " + secret)

        cases = (
            lambda url, **kwargs: (
                DeniedProjectResponse()
                if url == RESOURCE_MANAGER + PROJECT_NUMBER else normal_get(url, **kwargs)
            ),
            lambda url, **kwargs: (
                MalformedProjectResponse({})
                if url == RESOURCE_MANAGER + PROJECT_NUMBER else normal_get(url, **kwargs)
            ),
            lambda url, **kwargs: (
                (_ for _ in ()).throw(httpx.TimeoutException(secret))
                if url == RESOURCE_MANAGER + PROJECT_NUMBER else normal_get(url, **kwargs)
            ),
        )
        for failing_get in cases:
            with patch.dict(os.environ, environment(), clear=True):
                with self.assertRaises(HydrogenFreeTierError) as caught:
                    verify_project(secret, access_token="token", http_get=failing_get)
            self.assertNotIn(secret, str(caught.exception))

    def test_api_key_must_resolve_to_a_cloud_project(self):
        for parent in ("projects/not-a-number", "projects/987654321/locations/global"):
            with self.subTest(parent=parent), patch.dict(os.environ, environment(), clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project(
                        "fixture-key", access_token="token",
                        http_get=project_get(key_parent=parent),
                    )

    def test_billing_enabled_or_unknown_is_rejected(self):
        for billing in (
            {"projectId": PROJECT_ID, "billingEnabled": True,
             "billingAccountName": "billingAccounts/abc"},
            {"projectId": PROJECT_ID},
            {"projectId": "wrong-project", "billingEnabled": False,
             "billingAccountName": ""},
        ):
            with self.subTest(billing=billing), patch.dict(os.environ, environment(), clear=False):
                with self.assertRaisesRegex(HydrogenFreeTierError, "Billing"):
                    verify_project(
                        "fixture-key", access_token="token",
                        http_get=project_get(billing=billing),
                    )

    def test_hydrogen_model_must_be_listed_for_the_verified_key(self):
        with patch.dict(os.environ, environment(), clear=False):
            with self.assertRaisesRegex(HydrogenFreeTierError, "not listed"):
                verify_project(
                    "fixture-key", access_token="token",
                    http_get=project_get(models=[
                        {"name": "models/gemini-4-carbon",
                         "baseModelId": "gemini-4-carbon"}
                    ]),
                )

    def test_model_listing_without_generate_content_is_not_available(self):
        with patch.dict(os.environ, environment(), clear=False):
            with self.assertRaisesRegex(HydrogenFreeTierError, "not listed"):
                verify_project(
                    "fixture-key", access_token="token",
                    http_get=project_get(models=[
                        {"name": "models/gemini-4-hydrogen-001",
                         "baseModelId": MODEL_ID,
                         "supportedGenerationMethods": ["countTokens"]}
                    ]),
                )

    def test_native_base_model_id_is_used_for_identity(self):
        with patch.dict(os.environ, environment(), clear=True):
            result = verify_project(
                "fixture-key", access_token="token",
                http_get=project_get(models=[
                    {"name": "models/gemini-4-hydrogen-001",
                     "baseModelId": MODEL_ID,
                     "supportedGenerationMethods": ["generateContent"]}
                ]),
            )
        self.assertEqual(result.project_id, PROJECT_ID)
        self.assertTrue(result.model_available)

        now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
        observed, expires = (now - timedelta(minutes=5)).isoformat(), (now + timedelta(minutes=55)).isoformat()
        for metric, env_name in (
            ("rpm", "GEMINI_HYDROGEN_RPM_EVIDENCE"),
            ("input_tpm", "GEMINI_HYDROGEN_INPUT_TPM_EVIDENCE"),
            ("rpd", "GEMINI_HYDROGEN_RPD_EVIDENCE"),
        ):
            values = environment(now)
            values[env_name] = json.dumps({
                "schema_version": 1, "project_id": PROJECT_ID, "metric": metric,
                "value": 17, "source": "ai_studio_dashboard",
                "observed_at": observed, "expires_at": expires,
                "evidence_ref": "Synthetic dashboard evidence", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            })
            with patch.dict(os.environ, values, clear=True):
                partial = verify_project(
                    "fixture-key", access_token="token", http_get=project_get(), now=now,
                )
            self.assertEqual(partial.quota[metric], 17)
            for other in {"rpm", "input_tpm", "rpd"} - {metric}:
                self.assertIsNone(partial.quota[other])
            self.assertEqual(partial.quota["source"], "operator_attested_partial")

        values = environment(now)
        for metric, env_name in (
            ("rpm", "GEMINI_HYDROGEN_RPM_EVIDENCE"),
            ("input_tpm", "GEMINI_HYDROGEN_INPUT_TPM_EVIDENCE"),
            ("rpd", "GEMINI_HYDROGEN_RPD_EVIDENCE"),
        ):
            values[env_name] = json.dumps({
                "schema_version": 1, "project_id": PROJECT_ID, "metric": metric,
                "value": 17, "source": "ai_studio_dashboard",
                "observed_at": observed, "expires_at": expires,
                "evidence_ref": "Synthetic dashboard evidence", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            })
        with patch.dict(os.environ, values, clear=True):
            all_metrics = verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)
        self.assertEqual(all_metrics.quota["source"], "operator_attested_all_metrics")

        stale_one_metric = environment(now)
        for metric, env_name in (
            ("rpm", "GEMINI_HYDROGEN_RPM_EVIDENCE"),
            ("input_tpm", "GEMINI_HYDROGEN_INPUT_TPM_EVIDENCE"),
            ("rpd", "GEMINI_HYDROGEN_RPD_EVIDENCE"),
        ):
            stale_one_metric[env_name] = json.dumps({
                "schema_version": 1, "project_id": PROJECT_ID, "metric": metric,
                "value": 17, "source": "ai_studio_dashboard",
                "observed_at": observed, "expires_at": expires,
                "evidence_ref": "Synthetic dashboard evidence", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            })
        old_rpm = json.loads(stale_one_metric["GEMINI_HYDROGEN_RPM_EVIDENCE"])
        old_rpm["observed_at"] = (now - timedelta(hours=2)).isoformat()
        stale_one_metric["GEMINI_HYDROGEN_RPM_EVIDENCE"] = json.dumps(old_rpm)
        with patch.dict(os.environ, stale_one_metric, clear=True):
            with self.assertRaises(HydrogenFreeTierError):
                verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)

        bad_cases = (
            lambda item: item.update(observed_at=(now + timedelta(minutes=1)).isoformat()),
            lambda item: item.update(observed_at=(now - timedelta(hours=2)).isoformat()),
            lambda item: item.update(project_id="another-project"),
            lambda item: item.update(metric="rpd"),
            lambda item: item.update(operator_confirmation=False),
            lambda item: item.pop("evidence_ref"),
            lambda item: item.pop("observed_at"),
            lambda item: item.pop("expires_at"),
            lambda item: item.update(observed_at="not-a-timestamp"),
        )
        for mutate in bad_cases:
            values = environment(now)
            evidence = {
                "schema_version": 1, "project_id": PROJECT_ID, "metric": "rpm",
                "value": 17, "source": "ai_studio_dashboard",
                "observed_at": observed, "expires_at": expires,
                "evidence_ref": "Synthetic dashboard evidence", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            }
            mutate(evidence)
            values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = json.dumps(evidence)
            with patch.dict(os.environ, values, clear=True):
                with self.assertRaises(HydrogenFreeTierError):
                    verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)
        values = environment(now)
        values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = "{malformed"
        with patch.dict(os.environ, values, clear=True):
            with self.assertRaises(HydrogenFreeTierError):
                verify_project("fixture-key", access_token="token", http_get=project_get(), now=now)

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

    def test_safe_public_fixture_text_is_preserved(self):
        value = "Fix the public fixture's parser. Add tests for empty input and malformed UTF-8."
        self.assertEqual(assert_safe_text(value), value)

    def test_source_snapshot_rejects_sensitive_paths_and_contents(self):
        safe = {"app.py": "def main():\n    return 'public fixture'\n",
                "tests/test_sample.py": "def test_sample():\n    assert True\n"}
        self.assertEqual(assert_safe_snapshot(safe), safe)
        for path, text in (
            (".env", "SAFE_FOR_TEST=fixture"),
            ("config/credentials.yaml", "name: test"),
            ("keys/service-account.json", "{}"),
            ("private/id_rsa", "fixture"),
            ("settings.yaml", "api_key: real-looking-secret"),
        ):
            with self.subTest(path=path):
                with self.assertRaises(HydrogenFreeTierError):
                    assert_safe_snapshot({path: text})

    def test_stored_interaction_cursor_freshness_has_strict_twenty_hour_safety_window(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        cases = (
            ("inside boundary", (now - timedelta(hours=19, minutes=59, seconds=59)).isoformat(), True),
            ("exact boundary", (now - timedelta(hours=20)).isoformat(), False),
            ("outside boundary", (now - timedelta(hours=20, seconds=1)).isoformat(), False),
            ("one-day expiry", (now - timedelta(days=1)).isoformat(), False),
            ("future timestamp", (now + timedelta(seconds=1)).isoformat(), False),
            ("naive timestamp", "2026-12-20T11:00:00", False),
            ("malformed timestamp", "not-a-timestamp", False),
            ("missing timestamp", None, False),
        )
        for label, created_at, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(interaction_cursor_is_fresh(created_at, now=now), expected)

    def test_adapter_refuses_resume_without_a_fresh_provider_creation_timestamp(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        for created_at in (
            None,
            (now - timedelta(hours=20)).isoformat(),
            (now - timedelta(days=1)).isoformat(),
            (now + timedelta(seconds=1)).isoformat(),
        ):
            with self.subTest(created_at=created_at):
                with patch("gemini_hydrogen_free._utc_now", return_value=now):
                    with self.assertRaises(HydrogenFreeTierError):
                        adapter_for(
                            SimpleNamespace(interactions=SimpleNamespace(create=Mock())),
                            previous_interaction_id="interaction-expired",
                            continuation_token="opaque-cursor",
                            previous_interaction_created_at=created_at,
                        )

    def test_adapter_rejects_invalid_interaction_and_continuation_components(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(hours=1)).isoformat()
        cases = (
            ("C0-NUL", "bad\x00cursor"),
            ("C0-SOH", "bad\x01cursor"),
            ("C0-US", "bad\x1fcursor"),
            ("DEL", "bad\x7fcursor"),
            ("C1-start", "bad\x80cursor"),
            ("C1-end", "bad\x9fcursor"),
            ("empty", ""),
            ("over-limit", None),
            ("non-string", 17),
        )
        for component in ("previous_interaction_id", "continuation_token"):
            maximum = 256 if component == "previous_interaction_id" else 8192
            for label, bad_value in cases:
                with self.subTest(component=component, case=label):
                    if label == "over-limit":
                        bad_value = "x" * (maximum + 1)
                    kwargs = {
                        "previous_interaction_id": "interaction_valid-opaque",
                        "continuation_token": "opaque.cursor-token/segment",
                        "previous_interaction_created_at": fresh,
                    }
                    kwargs[component] = bad_value
                    with patch("gemini_hydrogen_free._utc_now", return_value=now):
                        with self.assertRaises(HydrogenFreeTierError):
                            adapter_for(
                                SimpleNamespace(interactions=SimpleNamespace(create=Mock())),
                                **kwargs,
                            )

    def test_opaque_interactions_cursor_is_preserved_in_private_checkpoint_history(self):
        history = [{
            "provider": "gemini",
            "model": MODEL_ID,
            "summary": "Public fixture analysis completed.",
            "provider_interaction_id": "interaction_opaque-123",
            "provider_interaction_created_at": "2026-12-14T20:00:00+00:00",
            "provider_continuation_token": "opaque.cursor-token_value/segment",
            "provider_continuation_pending": True,
        }]
        self.assertIs(assert_safe_history(history), history)
        self.assertEqual(history[0]["provider_continuation_token"],
                         "opaque.cursor-token_value/segment")

    def test_checkpoint_history_still_rejects_sensitive_command_output_with_cursor(self):
        history = [{
            "summary": "Public fixture analysis.",
            "recent_actions": [{
                "operation": "run_command",
                "result": "AWS_SECRET_ACCESS_KEY=actual-secret-value",
            }],
            "provider_interaction_id": "interaction_opaque-123",
            "provider_interaction_created_at": "2026-12-14T20:00:00+00:00",
            "provider_continuation_token": "opaque.cursor-token",
            "provider_continuation_pending": True,
        }]
        with self.assertRaises(HydrogenFreeTierError):
            assert_safe_history(history)

    def test_incomplete_or_malformed_cursor_is_discarded_for_checkpoint_recovery(self):
        invalid = [
            {"provider_interaction_id": "interaction-1",
             "provider_continuation_pending": True},
            {"provider_interaction_id": "interaction-1",
             "provider_interaction_created_at": "not-a-timestamp",
             "provider_continuation_token": "cursor",
             "provider_continuation_pending": True},
            {"provider_interaction_id": "interaction-1",
             "provider_interaction_created_at": "2026-12-14T20:00:00Z",
             "provider_continuation_token": "cursor",
             "provider_continuation_pending": 1},
        ]
        for item in invalid:
            with self.subTest(item=item):
                history = [{"summary": "Checkpointed workspace state.", **item}]
                self.assertIs(assert_safe_history(history), history)
                self.assertEqual(history, [{"summary": "Checkpointed workspace state."}])

    def test_tool_output_is_screened_before_it_can_become_follow_up_context(self):
        self.assertEqual(safe_tool_result({"exit_code": 0, "stdout": "2 passed"}).find("2 passed") >= 0, True)
        with self.assertRaises(HydrogenFreeTierError):
            safe_tool_result({"stdout": "token=secret-value-from-test"})

    def test_only_declared_client_function_tools_are_supported(self):
        declarations = GeminiHydrogenFreeAdapter._tools(TOOLS)
        self.assertEqual([item["name"] for item in declarations], ["coding_search"])
        with self.assertRaises(HydrogenFreeTierError):
            GeminiHydrogenFreeAdapter._tools([
                {"type": "code_execution", "name": "run_code"}
            ])

    def test_create_verification_snapshot_is_rechecked_after_writer_lock_acquisition(self):
        interaction = completed_interaction("interaction-preflight", output_text="Ready.")
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[stream_event(interaction)])
        ))
        verifier = Mock(return_value=VERIFIED)
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=verifier,
            initial_verification=VERIFIED, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        verifier.assert_not_called()
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
            patch("storage.settle_hydrogen_free_request"),
        ):
            adapter.create(MODEL_ID, [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Run the public fixture task."},
            ], TOOLS)
        self.assertEqual(verifier.call_count, 1)
        sdk.interactions.create.assert_called_once()

    def test_input_estimate_is_reserved_before_dispatch_and_failure_blocks_provider(self):
        interaction = completed_interaction("interaction-estimate", output_text="must not dispatch")
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[stream_event(interaction)])
        ))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request",
                  side_effect=ValueError("input TPM budget would be exceeded")) as reserve,
            patch("storage.settle_hydrogen_free_request") as settle,
            patch("storage.release_hydrogen_free_request") as release,
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System context"},
                    {"role": "user", "content": "A request that must be reserved first."},
                ], TOOLS)
        estimate = reserve.call_args.kwargs.get("estimated_input_tokens")
        self.assertIsInstance(estimate, int)
        self.assertGreater(estimate, 0)
        sdk.interactions.create.assert_not_called()
        settle.assert_not_called()
        release.assert_not_called()

    def test_streaming_uses_hydrogen_function_tools_and_provider_usage(self):
        call = {
            "type": "function_call", "id": "call-1", "name": "coding_search",
            "arguments": {"query": "parse"},
        }
        first = completed_interaction(
            "interaction-1", status="requires_action", steps=[call],
            input_tokens=120, output_tokens=32,
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[text_delta("Searching"), stream_event(first)])
        ))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event") as reserve,
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            result = adapter.create(
                model=MODEL_ID, messages=[
                    {"role": "system", "content": "Use approved host tools only."},
                    {"role": "user", "content": "Search the public fixture."},
                ], tools=TOOLS, tool_choice="auto", max_tokens=4096, temperature=0,
            )
        self.assertEqual(result.choices[0].message.content, "Searching")
        self.assertEqual(result.choices[0].message.tool_calls[0].function.name, "coding_search")
        self.assertEqual(result.usage.prompt_tokens, 120)
        self.assertEqual(result.usage.completion_tokens, 32)
        self.assertEqual(adapter.interaction_id, "interaction-1")
        kwargs = sdk.interactions.create.call_args.kwargs
        self.assertEqual(kwargs["model"], MODEL_ID)
        self.assertTrue(kwargs["stream"])
        self.assertFalse(kwargs["automatic_continuation"])
        self.assertTrue(kwargs["store"])
        self.assertIn("generation_config", kwargs)
        self.assertEqual(kwargs["generation_config"]["max_output_tokens"], 4096)
        self.assertEqual(len(kwargs["tools"]), 1)
        reserve.assert_called_once()
        settle.assert_called_once_with("quota-event", 120)

    def test_multiple_function_call_cycles_continue_with_interaction_id(self):
        first = completed_interaction(
            "interaction-1", status="requires_action",
            steps=[{"type": "function_call", "id": "call-1", "name": "coding_search",
                    "arguments": {"query": "parser"}}],
            input_tokens=30, output_tokens=8,
        )
        second = completed_interaction(
            "interaction-2", steps=[], input_tokens=60, output_tokens=12,
            output_text="The requested fixture was located.",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(side_effect=[
                [stream_event(first)],
                [text_delta("The requested fixture was located."), stream_event(second)],
            ])
        ))
        adapter = adapter_for(sdk)
        messages = [
            {"role": "system", "content": "Host tools only."},
            {"role": "user", "content": "Find a parser fixture."},
        ]
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
            patch("storage.settle_hydrogen_free_request"),
        ):
            first_response = adapter.create(MODEL_ID, messages, TOOLS)
            assistant = first_response.choices[0].message.model_dump()
            messages.extend([
                assistant,
                {"role": "tool", "tool_call_id": "call-1", "content": '{"matches": 1}'},
            ])
            second_response = adapter.create(MODEL_ID, messages, TOOLS)
        second_kwargs = sdk.interactions.create.call_args.kwargs
        self.assertEqual(second_kwargs["previous_interaction_id"], "interaction-1")
        self.assertEqual(second_kwargs["input"], [{
            "type": "function_result", "name": "coding_search",
            "call_id": "call-1",
            "result": [{"type": "text", "text": '{"matches": 1}'}],
        }])
        self.assertEqual(second_response.choices[0].message.content,
                         "The requested fixture was located.")
        self.assertEqual(adapter.interaction_id, "interaction-2")

    def test_host_managed_continuation_reserves_and_settles_each_hop(self):
        hop1 = completed_interaction(
            "interaction-hop-1", status="requires_continuation", input_tokens=15,
            output_tokens=7, continuation_token="decode-cursor-hop-1",
        )
        hop2 = completed_interaction(
            "interaction-hop-2", status="completed", input_tokens=25, output_tokens=11,
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [text_delta("first "), stream_event(hop1)],
            [text_delta("second"), stream_event(hop2)],
        ])))
        verifier = Mock(side_effect=[VERIFIED, VERIFIED, VERIFIED, VERIFIED])
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=verifier,
            initial_verification=VERIFIED, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        with (
            patch("storage.reserve_hydrogen_free_request",
                  side_effect=["quota-event-hop-1", "quota-event-hop-2"]) as reserve,
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            result = adapter.create(MODEL_ID, [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Continue as needed."},
            ], TOOLS)

        self.assertEqual(result.choices[0].message.content, "first second")
        self.assertEqual(result.usage.prompt_tokens, 40)
        self.assertEqual(result.usage.completion_tokens, 18)
        self.assertEqual(adapter.interaction_id, "interaction-hop-2")
        self.assertEqual(sdk.interactions.create.call_count, 2)
        first_kwargs = sdk.interactions.create.call_args_list[0].kwargs
        second_kwargs = sdk.interactions.create.call_args_list[1].kwargs
        self.assertFalse(first_kwargs["automatic_continuation"])
        self.assertIn("input", first_kwargs)
        self.assertFalse(second_kwargs["automatic_continuation"])
        self.assertEqual(second_kwargs["previous_interaction_id"], "interaction-hop-1")
        self.assertEqual(second_kwargs["continuation_token"], "decode-cursor-hop-1")
        self.assertNotIn("input", second_kwargs)
        self.assertEqual(reserve.call_count, 2)
        self.assertEqual(
            [call.args for call in settle.call_args_list],
            [("quota-event-hop-1", 15), ("quota-event-hop-2", 25)],
        )
        self.assertEqual(verifier.call_count, 2)

    def test_decode_continuation_paces_each_hop_for_unknown_and_configured_rpm(self):
        for rpm, expected_interval in (("", 60.0), ("20", 3.0)):
            with self.subTest(rpm=rpm):
                hop1 = completed_interaction(
                    "interaction-hop-1", status="requires_continuation",
                    input_tokens=15, output_tokens=7,
                    continuation_token="decode-cursor-hop-1",
                )
                hop2 = completed_interaction(
                    "interaction-hop-2", status="completed",
                    input_tokens=25, output_tokens=11,
                )
                sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
                    [text_delta("first "), stream_event(hop1)],
                    [text_delta("second"), stream_event(hop2)],
                ])))
                quota = {"rpm": int(rpm) if rpm else None, "input_tpm": None, "rpd": None}
                verification = ProjectVerification(
                    PROJECT_ID, PROJECT_NUMBER, True, False, True, quota,
                    VERIFIED.evidence_snapshot,
                )
                verifier = Mock(side_effect=[verification, verification])
                pace = Mock()
                adapter = GeminiHydrogenFreeAdapter(
                    "fixture-key", client=sdk, verifier=verifier,
                    initial_verification=verification, pace=pace,
                    public_source_verifier=lambda: True,
                )
                with (
                    patch("storage.reserve_hydrogen_free_request",
                          side_effect=["quota-event-hop-1", "quota-event-hop-2"]),
                    patch("storage.settle_hydrogen_free_request"),
                ):
                    adapter.create(MODEL_ID, [
                        {"role": "system", "content": "System"},
                        {"role": "user", "content": "Continue at a safe request pace."},
                    ], TOOLS)
                pace.assert_called_once_with(expected_interval)
                self.assertEqual(sdk.interactions.create.call_count, 2)

    def test_quota_exhaustion_between_decode_hops_preserves_cursor_without_second_dispatch(self):
        hop1 = completed_interaction(
            "interaction-hop-1", status="requires_continuation",
            input_tokens=15, output_tokens=7,
            continuation_token="decode-cursor-hop-1",
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[text_delta("partial"), stream_event(hop1)])
        ))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request",
                  side_effect=["quota-event-hop-1", ValueError("RPM exhausted")]) as reserve,
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            with self.assertRaises(HydrogenFreeTierError) as caught:
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Generate from the public fixture."},
                ], TOOLS)

        self.assertEqual(caught.exception.status_code, 429)
        self.assertEqual(sdk.interactions.create.call_count, 1)
        self.assertEqual(reserve.call_count, 2)
        settle.assert_called_once_with("quota-event-hop-1", 15)
        self.assertEqual(adapter.interaction_id, "interaction-hop-1")
        self.assertEqual(adapter.continuation_token, "decode-cursor-hop-1")
        self.assertTrue(adapter._continuation_pending)

    def test_stream_interruption_after_valid_continuation_preserves_cursor_for_resume(self):
        request_started_at = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        hop = completed_interaction(
            "interaction-partial", status="requires_continuation",
            input_tokens=18, output_tokens=9, continuation_token="cursor-token",
            created=request_started_at.isoformat(),
        )

        def interrupted_stream():
            # The documented interaction.created SSE payload has no created field.
            # The adapter must use the earlier request-start timestamp as a lower bound.
            yield interaction_created("interaction-partial")
            yield status_update(
                "interaction-partial", "in_progress", "newer-cursor-token",
                event_id="event-log-cursor-not-used",
            )
            yield text_delta("partial output from the next HTTP hop")
            raise httpx.ReadTimeout("stream interrupted after the latest status update")

        final = completed_interaction(
            "interaction-final", output_text="Recovered.",
            created=request_started_at.isoformat(),
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [text_delta("first hop"), stream_event(hop)],
            interrupted_stream(),
            [stream_event(final)],
        ])))
        adapter = adapter_for(sdk)
        with (
            patch("gemini_hydrogen_free._utc_now", return_value=request_started_at),
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event") as reserve,
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            with self.assertRaises(HydrogenFreeTierError) as caught:
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Continue the task."},
                ], TOOLS)
            self.assertEqual(caught.exception.status_code, 503)
            self.assertEqual(adapter.interaction_id, "interaction-partial")
            self.assertEqual(adapter.continuation_token, "newer-cursor-token")
            self.assertFalse(hasattr(adapter, "event_id"))
            self.assertEqual(adapter.interaction_created_at, request_started_at.isoformat())
            self.assertTrue(adapter._continuation_pending)
            self.assertEqual(sdk.interactions.create.call_count, 2)
            self.assertTrue(all(call.kwargs["automatic_continuation"] is False
                                for call in sdk.interactions.create.call_args_list))
            self.assertEqual(reserve.call_count, 2)
            self.assertEqual(settle.call_count, 2)
            self.assertEqual(
                [call.args for call in settle.call_args_list],
                [("quota-event", 18), ("quota-event", None)],
            )
            resumed = GeminiHydrogenFreeAdapter(
                "fixture-key", previous_interaction_id=adapter.interaction_id,
                continuation_token=adapter.continuation_token,
                previous_interaction_created_at=adapter.interaction_created_at,
                client=sdk, verifier=lambda _key: VERIFIED,
                public_source_verifier=lambda: True,
            )
            result = resumed.create(MODEL_ID, [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Verified workspace checkpoint context."},
            ], TOOLS)
        kwargs = sdk.interactions.create.call_args.kwargs
        self.assertEqual(kwargs["previous_interaction_id"], "interaction-partial")
        self.assertEqual(kwargs["continuation_token"], "newer-cursor-token")
        self.assertNotIn("input", kwargs)
        self.assertEqual(result.choices[0].message.content, "Recovered.")

    def test_expired_interaction_creation_time_blocks_second_continuation_dispatch(self):
        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        expired_created = (now - timedelta(hours=20, seconds=1)).isoformat()
        first = completed_interaction(
            "interaction-expired", status="requires_continuation",
            input_tokens=8, output_tokens=2, continuation_token="expired-cursor",
            created=expired_created,
        )
        second = completed_interaction("interaction-should-not-run", output_text="unexpected")
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [interaction_created("interaction-expired", created=expired_created), stream_event(first)],
            [interaction_created("interaction-should-not-run"), stream_event(second)],
        ])))
        with patch("gemini_hydrogen_free._utc_now", return_value=now):
            adapter = adapter_for(sdk)
            with (
                patch("storage.reserve_hydrogen_free_request", return_value="quota-event") as reserve,
                patch("storage.settle_hydrogen_free_request") as settle,
                self.assertRaisesRegex(HydrogenFreeTierError, "fresh creation time or beyond the retention safety limit"),
            ):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Continue only with a fresh stored Interaction."},
                ], TOOLS)
        self.assertEqual(sdk.interactions.create.call_count, 1)
        reserve.assert_called_once()
        settle.assert_called_once_with("quota-event", 8)
        self.assertEqual(adapter.interaction_created_at, expired_created)
        self.assertEqual(adapter.interaction_id, "interaction-expired")

    def test_status_update_cursor_validation_preserves_latest_valid_checkpoint(self):
        first = completed_interaction(
            "interaction-first", status="requires_continuation",
            input_tokens=18, output_tokens=9, continuation_token="cursor-first",
        )
        invalid_updates = [
            status_update(None, "in_progress", "new-token"),
            status_update("interaction-new", "in_progress", ""),
            status_update("interaction-new", "in_progress", 123),
            status_update("interaction-new", "in_progress", "x" * 8193),
            status_update("interaction-new", "in_progress", "bad\x1f-token"),
            status_update("interaction-new", "not-a-sdk-status", "new-token"),
            status_update("interaction-new", {}, "new-token"),
        ]
        for invalid in invalid_updates:
            def interrupted(update=invalid):
                yield update
                raise httpx.ReadTimeout("disconnect after malformed status update")
            sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
                [stream_event(first)], interrupted(),
            ])))
            adapter = adapter_for(sdk)
            with (
                patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
                patch("storage.settle_hydrogen_free_request"),
            ):
                with self.assertRaises(HydrogenFreeTierError):
                    adapter.create(MODEL_ID, [
                        {"role": "system", "content": "System"},
                        {"role": "user", "content": "Recover the safe cursor."},
                    ], TOOLS)
            with self.subTest(update=invalid):
                self.assertEqual(adapter.interaction_id, "interaction-first")
                self.assertEqual(adapter.continuation_token, "cursor-first")
                self.assertTrue(adapter._continuation_pending)

        def stale_after_new_valid():
            yield interaction_created("interaction-newest")
            yield status_update(
                "interaction-newest", "in_progress", "cursor-newest",
                event_id="opaque-event-id",
            )
            yield status_update(
                "interaction-older", "in_progress", "bad\x7f-token",
            )
            raise httpx.ReadTimeout("disconnect after stale malformed cursor")
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [stream_event(first)], stale_after_new_valid(),
        ])))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
            patch("storage.settle_hydrogen_free_request"),
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Keep the newest valid cursor."},
                ], TOOLS)
        self.assertEqual(adapter.interaction_id, "interaction-newest")
        self.assertEqual(adapter.continuation_token, "cursor-newest")

    def test_delayed_authenticated_source_revalidation_precedes_dispatch_timestamp(self):
        start = datetime(2026, 1, 5, 12, 0, 0, tzinfo=timezone.utc)
        verification_finished = start + timedelta(seconds=75)
        source_events = []
        clock_calls = []

        def current_time():
            clock_calls.append(True)
            return verification_finished + timedelta(seconds=len(clock_calls) - 1)

        values = environment(start)
        with patch.dict(os.environ, values, clear=True):
            verification = verify_project(
                "fixture-key", access_token="token", http_get=project_get(), now=start,
            )
        interaction = completed_interaction("interaction-delayed-check", output_text="Verified.")
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[stream_event(interaction)])
        ))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk, verifier=lambda _key: verification,
            initial_verification=verification, pace=lambda _seconds: None,
            public_source_verifier=lambda: source_events.append("authenticated-public-source") or True,
        )
        with (
            patch.dict(os.environ, values, clear=True),
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", side_effect=current_time),
            patch("storage.dispatch_hydrogen_free_request", self.dispatch_real),
        ):
            adapter.create(MODEL_ID, [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Wait for source verification before reserving."},
            ], TOOLS)
        self.assertEqual(source_events, ["authenticated-public-source"])
        self.assertEqual(len(clock_calls), 3)
        with self.connect() as db:
            row = db.execute(
                "SELECT created_at, reservation_status FROM hydrogen_free_quota_events"
            ).fetchone()
        self.assertEqual(
            row["created_at"],
            (verification_finished + timedelta(seconds=1)).isoformat(),
        )
        self.assertEqual(row["reservation_status"], "settled")

    def test_stream_status_update_usage_is_used_when_interrupted_hop_reports_it(self):
        first = completed_interaction(
            "interaction-first", status="requires_continuation",
            input_tokens=10, output_tokens=4, continuation_token="cursor-first",
        )
        usage = SimpleNamespace(total_input_tokens=22, total_output_tokens=6)
        def interrupted():
            yield interaction_created("interaction-mid")
            yield status_update(
                "interaction-mid", "in_progress", "cursor-mid",
                usage=usage,
            )
            raise httpx.ReadTimeout("disconnect with usage metadata")
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [stream_event(first)], interrupted(),
        ])))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request", side_effect=["quota-first", "quota-mid"]),
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Read usage from status updates."},
                ], TOOLS)
        self.assertEqual(
            [call.args for call in settle.call_args_list],
            [("quota-first", 10), ("quota-mid", 22)],
        )
        self.assertEqual(adapter.interaction_id, "interaction-mid")
        self.assertEqual(adapter.continuation_token, "cursor-mid")

    def test_concurrent_adapters_share_atomic_project_rolling_window(self):
        barrier = threading.Barrier(2)
        verified = verified_fixture()
        sdks = []
        adapters = []
        for index in range(2):
            interaction = completed_interaction(
                f"interaction-concurrent-{index}", output_text="Concurrent result."
            )
            sdk = SimpleNamespace(interactions=SimpleNamespace(
                create=Mock(return_value=[stream_event(interaction)])
            ))
            sdks.append(sdk)
            adapters.append(GeminiHydrogenFreeAdapter(
                "fixture-key", client=sdk, verifier=lambda _key: verified,
                initial_verification=verified, pace=lambda _seconds: None,
                public_source_verifier=lambda: (barrier.wait(timeout=5), True)[1],
            ))

        def attempt(adapter):
            try:
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Compete for the project request window."},
                ], TOOLS)
                return "dispatched"
            except HydrogenFreeTierError as error:
                return error.status_code

        with (
            patch.dict(os.environ, dict(verified.evidence_snapshot.environment), clear=True),
            patch("storage.connect", self.connect),
            patch("storage.dispatch_hydrogen_free_request", self.dispatch_real),
            ThreadPoolExecutor(max_workers=2) as executor,
        ):
            results = list(executor.map(attempt, adapters))

        self.assertEqual(results.count("dispatched"), 1)
        self.assertEqual(results.count(429), 1)
        self.assertEqual(sum(sdk.interactions.create.call_count for sdk in sdks), 1)
        with self.connect() as db:
            rows = db.execute(
                "SELECT reservation_status, input_tokens FROM hydrogen_free_quota_events"
            ).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["reservation_status"], "settled")
        self.assertEqual(rows[0]["input_tokens"], 12)

    def test_sdk_and_public_source_checks_precede_reservation_and_dispatch(self):
        events = []
        interaction = completed_interaction("interaction-order", output_text="Ordered.")
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(side_effect=lambda **_kwargs: events.append("provider") or [stream_event(interaction)])
        ))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", verifier=lambda _key: VERIFIED,
            initial_verification=VERIFIED, pace=lambda _seconds: None,
            public_source_verifier=lambda: events.append("source") or True,
        )
        adapter._sdk = Mock(side_effect=lambda: events.append("sdk") or sdk)
        with (
            patch("storage.reserve_hydrogen_free_request",
                  side_effect=lambda *_args, **_kwargs: events.append("reserve") or "ordered-event"),
            patch("storage.dispatch_hydrogen_free_request",
                  side_effect=lambda *_args, **_kwargs: events.append("dispatch")),
            patch("storage.settle_hydrogen_free_request"),
        ):
            adapter.create(MODEL_ID, [
                {"role": "system", "content": "System"},
                {"role": "user", "content": "Verify order."},
            ], TOOLS)
        self.assertEqual(events, ["sdk", "source", "reserve", "dispatch", "provider"])

    def test_visibility_revoked_after_start_authorization_blocks_first_inference(self):
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[])))
        checker = Mock(side_effect=HydrogenFreeTierError("repository is no longer public"))
        adapter = adapter_for(sdk, public_source_verifier=checker)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="reservation") as reserve,
            patch("storage.release_hydrogen_free_request") as release,
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Approved public snapshot task."},
                ], TOOLS)
        sdk.interactions.create.assert_not_called()
        reserve.assert_not_called()
        release.assert_not_called()
        settle.assert_not_called()

    def test_visibility_is_rechecked_before_every_continuation_http_hop(self):
        first = completed_interaction(
            "interaction-first", status="requires_continuation",
            input_tokens=15, output_tokens=7, continuation_token="cursor-first",
        )
        checker = Mock(side_effect=[True, False])
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[stream_event(first)])
        ))
        adapter = adapter_for(sdk, public_source_verifier=checker)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="reservation") as reserve,
            patch("storage.settle_hydrogen_free_request"),
            patch("storage.release_hydrogen_free_request") as release,
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Continuation task."},
                ], TOOLS)
        self.assertEqual(checker.call_count, 2)
        self.assertEqual(sdk.interactions.create.call_count, 1)
        self.assertEqual(adapter.interaction_id, "interaction-first")
        self.assertEqual(adapter.continuation_token, "cursor-first")
        self.assertTrue(adapter._continuation_pending)
        release.assert_not_called()
        self.assertEqual(reserve.call_count, 1)

    def test_input_tpm_reservation_blocks_95_plus_20_and_allows_80_plus_20(self):
        with patch("storage.connect", self.connect):
            used = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=95,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(used, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(used, 95)
            with self.assertRaisesRegex(ValueError, "budget would be exceeded"):
                storage.reserve_hydrogen_free_request(
                    PROJECT_ID, estimated_input_tokens=20,
                    rpm_limit=100, input_tpm_limit=100,
                )

            exact = storage.reserve_hydrogen_free_request(
                "boundary-project", estimated_input_tokens=80,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(exact, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(exact, 80)
            boundary = storage.reserve_hydrogen_free_request(
                "boundary-project", estimated_input_tokens=20,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(boundary, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(boundary, 20)

    def test_concurrent_input_tpm_reservations_cannot_oversubscribe_budget(self):
        with patch("storage.connect", self.connect):
            existing = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=80,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(existing, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(existing, 80)
            barrier = threading.Barrier(2)

            def reserve():
                barrier.wait()
                try:
                    event = storage.reserve_hydrogen_free_request(
                        PROJECT_ID, estimated_input_tokens=15,
                        rpm_limit=100, input_tpm_limit=100,
                    )
                    return ("reserved", event)
                except ValueError as error:
                    return ("blocked", str(error))

            with ThreadPoolExecutor(max_workers=2) as executor:
                results = list(executor.map(lambda _index: reserve(), range(2)))
        self.assertEqual(sum(item[0] == "reserved" for item in results), 1)
        self.assertEqual(sum(item[0] == "blocked" for item in results), 1)

    def test_provider_usage_reconciles_below_and_above_estimates(self):
        with patch("storage.connect", self.connect):
            lower = storage.reserve_hydrogen_free_request(
                "lower-project", estimated_input_tokens=20,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(lower, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(lower, 10)
            allowed = storage.reserve_hydrogen_free_request(
                "lower-project", estimated_input_tokens=90,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(allowed, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(allowed, 90)

            higher = storage.reserve_hydrogen_free_request(
                "higher-project", estimated_input_tokens=20,
                rpm_limit=100, input_tpm_limit=100,
            )
            self.dispatch(higher, rpm_limit=100, input_tpm_limit=100)
            storage.settle_hydrogen_free_request(higher, 25)
            with self.assertRaisesRegex(ValueError, "budget would be exceeded"):
                storage.reserve_hydrogen_free_request(
                    "higher-project", estimated_input_tokens=76,
                    rpm_limit=100, input_tpm_limit=100,
                )

    def test_failed_settlement_transaction_keeps_estimate_reserved(self):
        with patch("storage.connect", self.connect):
            event = storage.reserve_hydrogen_free_request(
                "failure-project", estimated_input_tokens=80,
                rpm_limit=100, input_tpm_limit=100,
            )
            real_connect = self.connect

            class FailingConnection:
                def __init__(self):
                    self.db = real_connect()
                def __enter__(self):
                    self.db.__enter__()
                    return self
                def __exit__(self, *args):
                    return self.db.__exit__(*args)
                def execute(self, sql, params=()):
                    if sql.lstrip().startswith("UPDATE hydrogen_free_quota_events"):
                        raise sqlite3.OperationalError("simulated settlement failure")
                    return self.db.execute(sql, params)

            self.dispatch(event, rpm_limit=100, input_tpm_limit=100)
            with patch("storage.connect", FailingConnection):
                with self.assertRaises(sqlite3.OperationalError):
                    storage.settle_hydrogen_free_request(event, 25)
                with self.assertRaises(sqlite3.OperationalError):
                    storage.settle_hydrogen_free_request(event, None)
            # Restoring SQLite does not convert the dispatched estimate into
            # known usage: the durable dispatch state remains TPM-unknown.
            with self.assertRaisesRegex(ValueError, "usage is unknown"):
                storage.reserve_hydrogen_free_request(
                    "failure-project", estimated_input_tokens=76,
                    rpm_limit=100, input_tpm_limit=100,
                )

    def test_stream_error_429_is_not_retried_or_reclassified(self):
        error_event = SimpleNamespace(
            event_type="error", error=SimpleNamespace(code=429, message="quota"),
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[error_event])
        ))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
            patch("storage.settle_hydrogen_free_request") as settle,
        ):
            with self.assertRaises(HydrogenFreeTierError) as caught:
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Try once."},
                ], TOOLS)
        self.assertEqual(caught.exception.status_code, 429)
        settle.assert_called_once_with("quota-event", None)
        sdk.interactions.create.assert_called_once()

    def test_malformed_explicit_quota_limits_fail_closed_before_provider_dispatch(self):
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock()))
        now = datetime.now(timezone.utc)
        for configured_evidence in (
            "{malformed",
            json.dumps({
                "schema_version": 1, "project_id": PROJECT_ID, "metric": "rpm",
                "value": 0, "source": "ai_studio_dashboard",
                "observed_at": (now - timedelta(minutes=5)).isoformat(),
                "expires_at": (now + timedelta(minutes=55)).isoformat(),
                "evidence_ref": "Synthetic dashboard record", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            }),
            json.dumps({
                "schema_version": 1, "project_id": PROJECT_ID, "metric": "rpm",
                "value": 20, "source": "ai_studio_dashboard",
                "observed_at": (now + timedelta(minutes=1)).isoformat(),
                "expires_at": (now + timedelta(minutes=55)).isoformat(),
                "evidence_ref": "Synthetic dashboard record", "operator_id": "fixture-operator",
                "operator_confirmation": True,
            }),
        ):
            values = environment(now)
            values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = configured_evidence
            verifier = lambda _key: verify_project(
                "fixture-key", access_token="token", http_get=project_get(), now=now,
            )
            adapter = GeminiHydrogenFreeAdapter(
                "fixture-key", client=sdk, verifier=verifier,
                initial_verification=VERIFIED, pace=lambda _seconds: None,
                public_source_verifier=lambda: True,
            )
            with self.subTest(evidence=configured_evidence[:30]):
                with (
                    patch.dict(os.environ, values, clear=True),
                    patch("storage.reserve_hydrogen_free_request") as reserve,
                    self.assertRaises(HydrogenFreeTierError),
                ):
                    adapter.create(MODEL_ID, [
                        {"role": "system", "content": "System"},
                        {"role": "user", "content": "Do not dispatch with malformed quota evidence."},
                    ], TOOLS)
                reserve.assert_not_called()
                sdk.interactions.create.assert_not_called()

        # An independently expiring attestation blocks the next HTTP hop before
        # another reservation is created; the first hop remains settled.
        current = verified_fixture()
        expired_verifier = Mock(side_effect=[
            current, HydrogenFreeTierError("operator attestation expired"),
        ])
        expired_sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(side_effect=[
            [stream_event(completed_interaction(
                "attestation-hop-1", status="requires_continuation",
                input_tokens=8, output_tokens=2, continuation_token="attestation-cursor",
            ))],
            [stream_event(completed_interaction(
                "attestation-hop-2", output_text="must not be requested",
            ))],
        ])))
        expired_adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=expired_sdk, verifier=expired_verifier,
            initial_verification=current, pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )
        with (
            patch("storage.reserve_hydrogen_free_request",
                  side_effect=["attestation-hop-1", "attestation-hop-2"]) as attestation_reserve,
            patch("storage.release_hydrogen_free_request") as attestation_release,
            patch("storage.settle_hydrogen_free_request") as attestation_settle,
        ):
            with self.assertRaisesRegex(HydrogenFreeTierError, "attestation expired"):
                expired_adapter.create(MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Attestation expired after chain creation."},
                ], TOOLS)
        self.assertEqual(expired_sdk.interactions.create.call_count, 1)
        self.assertEqual(attestation_reserve.call_count, 1)
        attestation_release.assert_not_called()
        attestation_reserve.assert_called_once()
        attestation_settle.assert_called_once_with("attestation-hop-1", 8)

    def test_model_requested_function_arguments_are_screened_before_host_authorization(self):
        interaction = completed_interaction(
            "interaction-sensitive-call", status="requires_action",
            steps=[{
                "type": "function_call", "id": "call-sensitive",
                "name": "coding_search",
                "arguments": {"query": "AWS_SECRET_ACCESS_KEY=realistic-secret-value"},
            }],
        )
        sdk = SimpleNamespace(interactions=SimpleNamespace(
            create=Mock(return_value=[stream_event(interaction)])
        ))
        adapter = adapter_for(sdk)
        with (
            patch("storage.reserve_hydrogen_free_request", return_value="quota-event"),
            patch("storage.settle_hydrogen_free_request"),
        ):
            with self.assertRaises(HydrogenFreeTierError):
                adapter.create(MODEL_ID, [
                    {"role": "system", "content": "Only use host tools."},
                    {"role": "user", "content": "Search the fixture."},
                ], TOOLS)
        sdk.interactions.create.assert_called_once()

    def test_model_alias_or_unsupported_request_option_is_rejected(self):
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock()))
        adapter = adapter_for(sdk)
        with self.assertRaises(HydrogenFreeTierError):
            adapter.create("google/gemini-4-hydrogen", [], TOOLS)
        with self.assertRaises(HydrogenFreeTierError):
            adapter.create(MODEL_ID, [], TOOLS, temperature=0.5)
        sdk.interactions.create.assert_not_called()


class GeminiHydrogenF03FollowupTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.database = os.path.join(self.directory.name, "quota.sqlite3")

    def tearDown(self):
        self.directory.cleanup()

    def connect(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def test_cold_cache_pacific_zone_is_resolved_before_writer_transactions(self):
        import importlib

        # Force module initialization to resolve the timezone with an empty
        # process-wide ZoneInfo cache, independent of other test imports.
        ZoneInfo.clear_cache()
        importlib.reload(storage)
        pacific = storage.PACIFIC_TIMEZONE
        self.assertEqual(pacific.key, "America/Los_Angeles")
        self.assertEqual(
            datetime(2026, 1, 15, 12, tzinfo=timezone.utc)
            .astimezone(pacific).utcoffset(),
            timedelta(hours=-8),
        )
        self.assertEqual(
            datetime(2026, 7, 15, 12, tzinfo=timezone.utc)
            .astimezone(pacific).utcoffset(),
            timedelta(hours=-7),
        )

        # Evict the constructor cache again. The prebuilt timezone object
        # remains valid; any attempt to construct ZoneInfo from either ledger
        # path now fails deterministically, including on a cold-cache runner.
        ZoneInfo.clear_cache()
        with (
            patch("storage.connect", self.connect),
            patch.object(
                storage, "ZoneInfo",
                side_effect=AssertionError("ZoneInfo construction entered a ledger transaction"),
            ),
        ):
            event_id = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=12,
                rpm_limit=10, input_tpm_limit=100, rpd_limit=10,
            )
            storage.dispatch_hydrogen_free_request(
                event_id, rpm_limit=10, input_tpm_limit=100, rpd_limit=10,
            )

        with self.connect() as db:
            row = db.execute(
                "SELECT reservation_status FROM hydrogen_free_quota_events WHERE event_id=?",
                (event_id,),
            ).fetchone()
        self.assertEqual(row["reservation_status"], "dispatched")

    def test_schema_version_one_to_two_migration_preserves_usage_and_identity(self):
        current = datetime(2026, 12, 19, 20, 0, tzinfo=timezone.utc)
        created = (current - timedelta(seconds=20)).isoformat()
        settled_at = (current - timedelta(seconds=10)).isoformat()
        settled_id = "a" * 32
        dispatched_id = "b" * 32

        # This is the v1 ledger shape: dispatch-state accounting exists, while
        # the two immutable evidence-binding columns have not been added yet.
        with self.connect() as db:
            db.execute("""
                CREATE TABLE hydrogen_free_quota_events (
                    event_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    model_id TEXT NOT NULL DEFAULT 'gemini-4-hydrogen',
                    input_tokens INTEGER,
                    estimated_input_tokens INTEGER,
                    created_at TEXT NOT NULL,
                    settled_at TEXT,
                    dispatch_started_at TEXT,
                    reservation_status TEXT NOT NULL DEFAULT 'unknown'
                )
            """)
            db.execute("""
                CREATE TABLE hydrogen_free_quota_schema_version (
                    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
                    version INTEGER NOT NULL
                )
            """)
            db.execute(
                "INSERT INTO hydrogen_free_quota_schema_version(singleton, version) VALUES (1, 1)"
            )
            db.execute("""
                INSERT INTO hydrogen_free_quota_events(
                    event_id, project_id, model_id, input_tokens,
                    estimated_input_tokens, created_at, settled_at,
                    dispatch_started_at, reservation_status
                ) VALUES (?, ?, 'gemini-4-hydrogen', 37, 45, ?, ?, ?, 'settled')
            """, (settled_id, "settled-project", created, settled_at, created))
            db.execute("""
                INSERT INTO hydrogen_free_quota_events(
                    event_id, project_id, model_id, input_tokens,
                    estimated_input_tokens, created_at, settled_at,
                    dispatch_started_at, reservation_status
                ) VALUES (?, ?, 'gemini-4-hydrogen', NULL, 22, ?, NULL, ?, 'dispatched')
            """, (dispatched_id, "dispatched-project", created, created))

        with patch("storage.connect", self.connect):
            storage.init_hydrogen_free_quota_schema()
            with self.connect() as db:
                first_rows = [
                    dict(row) for row in db.execute(
                        "SELECT * FROM hydrogen_free_quota_events ORDER BY event_id"
                    ).fetchall()
                ]
                first_version = db.execute(
                    "SELECT version FROM hydrogen_free_quota_schema_version WHERE singleton=1"
                ).fetchone()["version"]
                columns = {
                    row["name"] for row in db.execute(
                        "PRAGMA table_info(hydrogen_free_quota_events)"
                    ).fetchall()
                }
            storage.init_hydrogen_free_quota_schema()
            with self.connect() as db:
                second_rows = [
                    dict(row) for row in db.execute(
                        "SELECT * FROM hydrogen_free_quota_events ORDER BY event_id"
                    ).fetchall()
                ]
                second_version = db.execute(
                    "SELECT version FROM hydrogen_free_quota_schema_version WHERE singleton=1"
                ).fetchone()["version"]

        self.assertEqual(first_version, 2)
        self.assertEqual(second_version, 2)
        self.assertEqual(first_rows, second_rows)
        self.assertEqual(
            [(row["event_id"], row["project_id"]) for row in second_rows],
            [(settled_id, "settled-project"), (dispatched_id, "dispatched-project")],
        )
        settled = next(row for row in second_rows if row["event_id"] == settled_id)
        dispatched = next(row for row in second_rows if row["event_id"] == dispatched_id)
        self.assertEqual(settled["input_tokens"], 37)
        self.assertEqual(settled["reservation_status"], "settled")
        self.assertEqual(settled["settled_at"], settled_at)
        self.assertEqual(dispatched["input_tokens"], None)
        self.assertEqual(dispatched["reservation_status"], "dispatched")
        self.assertEqual(dispatched["estimated_input_tokens"], 22)
        self.assertTrue({
            "evidence_fingerprint", "evidence_expires_at",
        }.issubset(columns))
        self.assertIsNone(settled["evidence_fingerprint"])
        self.assertIsNone(dispatched["evidence_expires_at"])

        # Real reservation accounting must continue to use authoritative
        # settled usage and must treat a dispatched row as unknown, never safe.
        with (
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", return_value=current),
        ):
            with self.assertRaisesRegex(ValueError, "would be exceeded"):
                storage.reserve_hydrogen_free_request(
                    "settled-project", estimated_input_tokens=4,
                    rpm_limit=100, input_tpm_limit=40, rpd_limit=100,
                )
            with self.assertRaisesRegex(ValueError, "usage is unknown"):
                storage.reserve_hydrogen_free_request(
                    "dispatched-project", estimated_input_tokens=4,
                    rpm_limit=100, input_tpm_limit=100, rpd_limit=100,
                )

    def test_failed_writer_wait_authorization_releases_only_current_reservation(self):
        now = datetime.now(timezone.utc)
        values = environment(now)
        values["GEMINI_HYDROGEN_RPM_EVIDENCE"] = _quota_evidence(
            now, "rpm", value=20,
        )
        with patch.dict(os.environ, values, clear=True):
            verification = verify_project(
                "fixture-key", access_token="token",
                http_get=project_get(), now=now,
            )
        snapshot_environment = dict(verification.evidence_snapshot.environment)

        # Preserve an older dispatched row in the same project. The new failed
        # authorization may delete only its own still-reserved row.
        with (
            patch.dict(os.environ, snapshot_environment, clear=True),
            patch("storage.connect", self.connect),
            patch("storage._utc_datetime", return_value=now - timedelta(minutes=2)),
        ):
            historical_id = storage.reserve_hydrogen_free_request(
                PROJECT_ID, estimated_input_tokens=7, rpm_limit=100,
            )
            storage.dispatch_hydrogen_free_request(
                historical_id, rpm_limit=100,
            )

        raw_reserve = storage.reserve_hydrogen_free_request
        raw_dispatch = storage.dispatch_hydrogen_free_request
        reserved = threading.Event()
        lock_acquired = threading.Event()
        release_lock = threading.Event()
        dispatch_entered = threading.Event()
        new_event_ids = []
        sdk = SimpleNamespace(interactions=SimpleNamespace(create=Mock(return_value=[
            stream_event(completed_interaction("must-not-dispatch"))
        ])))
        adapter = GeminiHydrogenFreeAdapter(
            "fixture-key", client=sdk,
            verifier=lambda _key: verification,
            initial_verification=verification,
            pace=lambda _seconds: None,
            public_source_verifier=lambda: True,
        )

        def reserve(*args, **kwargs):
            event_id = raw_reserve(*args, **kwargs)
            new_event_ids.append(event_id)
            reserved.set()
            if not lock_acquired.wait(5):
                raise AssertionError("Writer lock holder did not acquire the SQLite lock.")
            return event_id

        def hold_writer():
            if not reserved.wait(5):
                raise AssertionError("Reservation did not complete before writer lock.")
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                lock_acquired.set()
                if not release_lock.wait(5):
                    raise AssertionError("Test did not release the SQLite writer lock.")

        def dispatch(*args, **kwargs):
            dispatch_entered.set()
            return raw_dispatch(*args, **kwargs)

        holder = threading.Thread(target=hold_writer)
        holder.start()
        try:
            with (
                patch.dict(os.environ, snapshot_environment, clear=True),
                patch("storage.connect", self.connect),
                patch("storage.reserve_hydrogen_free_request", side_effect=reserve),
                patch("storage.dispatch_hydrogen_free_request", side_effect=dispatch),
                ThreadPoolExecutor(max_workers=1) as executor,
            ):
                future = executor.submit(adapter.create, MODEL_ID, [
                    {"role": "system", "content": "System"},
                    {"role": "user", "content": "Mutate evidence while dispatch waits for the writer lock."},
                ], TOOLS)
                self.assertTrue(dispatch_entered.wait(5))
                changed = json.loads(os.environ["GEMINI_HYDROGEN_RPM_EVIDENCE"])
                changed["value"] = 21
                os.environ["GEMINI_HYDROGEN_RPM_EVIDENCE"] = json.dumps(changed)
                release_lock.set()
                with self.assertRaisesRegex(HydrogenFreeTierError, "changed before dispatch"):
                    future.result(timeout=5)
        finally:
            release_lock.set()
            holder.join(timeout=5)

        self.assertFalse(holder.is_alive())
        self.assertEqual(len(new_event_ids), 1)
        self.assertNotEqual(new_event_ids[0], historical_id)
        sdk.interactions.create.assert_not_called()
        with self.connect() as db:
            rows = db.execute("""
                SELECT event_id, reservation_status
                  FROM hydrogen_free_quota_events
                 ORDER BY event_id
            """).fetchall()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["event_id"], historical_id)
        self.assertEqual(rows[0]["reservation_status"], "dispatched")


if __name__ == "__main__":
    unittest.main()

"""Security tests for Gemini 4 Hydrogen Free Tier developer selection."""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from coding_chain import (
    SUPPORTED, authorize, catalog, free_candidates, hydrogen_free_candidate, run_chain,
)
from coding_routes import StartApprovalRequest, _start_snapshot, _validate_start, authorize_start
from providers import is_developer_only_model
from terminal_runner import CodingError


HYDROGEN = {"provider": "gemini", "model": "gemini-4-hydrogen"}
VERIFIED = True


def request_on_surface(enabled):
    return SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace(hydrogen_free_surface=enabled)
    ))


class GeminiHydrogenFreeSelectionTests(unittest.TestCase):
    def test_developer_only_identity_aliases_never_enter_general_free_catalog(self):
        aliases = (
            "gemini-4-hydrogen",
            "models/gemini-4-hydrogen",
            "google/gemini-4-hydrogen",
            "google/gemini-4-hydrogen:free",
            "models/google/gemini-4-hydrogen:free",
        )
        for alias in aliases:
            with self.subTest(alias=alias):
                self.assertTrue(is_developer_only_model(alias))
        safe = {"id": "gemini-3.5-flash-lite", "name": "Flash Lite",
                "free_tier": True, "capabilities": {"tools": True},
                "context_length": 128_000}
        listed_hydrogen = {"id": "google/gemini-4-hydrogen:free",
                           "name": "Hydrogen", "free": True,
                           "capabilities": {"tools": True},
                           "context_length": 1_048_576}
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("providers.discover_free_models", return_value=[safe, listed_hydrogen]),
        ):
            self.assertEqual([x["model"] for x in free_candidates("gemini")],
                             ["gemini-3.5-flash-lite"])

    @patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED)
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_hydrogen_candidate_requires_verified_free_project(self, enabled, key, verify):
        candidate = hydrogen_free_candidate()
        self.assertEqual(candidate["model"], "gemini-4-hydrogen")
        self.assertEqual(candidate["provider"], "gemini")
        self.assertTrue(candidate["free_tier"])
        self.assertTrue(candidate["developer_only"])
        self.assertEqual(candidate["name"], "Gemini 4 Hydrogen (Free Tier)")
        self.assertNotIn("project_id", candidate)
        self.assertNotIn("quota", candidate)
        self.assertNotIn("paid", candidate)
        self.assertNotIn("input_usd_per_million", candidate)
        verify.assert_called_once_with("fixture-key")

    @patch("gemini_hydrogen_free.verify_free_tier_model", side_effect=RuntimeError("billing unknown"))
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_candidate_is_unavailable_when_model_is_not_listed(self, enabled, key, verify):
        self.assertIsNone(hydrogen_free_candidate())

    def test_hydrogen_is_not_in_catalog_without_dedicated_surface(self):
        with (
            patch("coding_chain.free_candidates", return_value=[]),
            patch("coding_chain.hydrogen_free_candidate") as candidate,
        ):
            result = catalog()
        self.assertNotIn("gemini-4-hydrogen", {m["model"] for m in result["models"]})
        candidate.assert_not_called()

    @patch("coding_chain.free_candidates", return_value=[])
    @patch("coding_chain.hydrogen_free_candidate", return_value={
        **HYDROGEN, "name": "Gemini 4 Hydrogen — Free Tier", "free_tier": True,
        "developer_only": True,
    })
    def test_hydrogen_is_advertised_only_on_dedicated_catalog(self, candidate, free):
        result = catalog(allow_hydrogen_free=True)
        hydrogen = next(m for m in result["models"] if m["model"] == "gemini-4-hydrogen")
        self.assertTrue(hydrogen["developer_only"])
        self.assertNotIn("quota", hydrogen)
        candidate.assert_called_once()

    def test_authorize_rechecks_exact_provider_model_visibility(self):
        with (
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED) as verify,
        ):
            authorize(HYDROGEN)
        verify.assert_called_once_with("fixture-key")

    def test_provider_substitution_for_hydrogen_alias_is_rejected_before_source_load(self):
        with self.assertRaisesRegex(CodingError, "restricted to the dedicated Gemini"):
            authorize({"provider": "openrouter", "model": "google/gemini-4-hydrogen:free"})

    def test_run_chain_rejects_provider_substitution_before_source_access(self):
        with self.assertRaises(CodingError):
            run_chain(
                167, threading.Event(), lambda *args, **kwargs: None,
                selections=[{"provider": "openrouter", "model": "models/google/gemini-4-hydrogen:free"}],
                source=lambda: self.fail("A substituted model must be rejected before source retrieval"),
                use_github_source=False,
            )

    def test_hydrogen_cannot_be_combined_with_fallback_or_provider_substitution(self):
        with self.assertRaisesRegex(CodingError, "cannot include alternative providers"):
            run_chain(
                167, threading.Event(), lambda *args, **kwargs: None,
                selections=[HYDROGEN, {"provider": "groq", "model": "openai/gpt-oss-120b"}],
                source=lambda: self.fail("No source should be read for a fallback configuration"),
                use_github_source=False,
            )

    def test_hydrogen_cannot_request_workplace_memory(self):
        with self.assertRaisesRegex(CodingError, "Workplace memory is disabled"):
            run_chain(
                167, threading.Event(), lambda *args, **kwargs: None,
                selections=[HYDROGEN], include_workplace_memory=True,
                source=lambda: self.fail("Memory rejection must precede source retrieval"),
                use_github_source=False,
            )

    def test_run_chain_requires_snapshot_bound_public_source_authorization(self):
        with (
            patch("github_coding.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
        ):
            with self.assertRaisesRegex(CodingError, "snapshot-bound public GitHub source"):
                run_chain(
                    167, threading.Event(), lambda *args, **kwargs: None,
                    selections=[HYDROGEN],
                    source=lambda: self.fail("Missing source authorization must fail before reading source"),
                    use_github_source=True,
                )

    def test_run_chain_rejects_source_snapshot_substitution_before_issue_or_model_work(self):
        revision = "a" * 40
        files = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'safe'\n",
            "scripts/check.py": "pass\n",
        }
        authorization = {
            "repository": "Yang-128/frisbee", "revision": revision,
            "snapshot_sha256": "0" * 64,
        }
        with (
            patch("github_coding.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED),
        ):
            with self.assertRaisesRegex(CodingError, "snapshot changed after authorization"):
                run_chain(
                    167, threading.Event(), lambda *args, **kwargs: None,
                    selections=[HYDROGEN],
                    source=lambda: (revision, files),
                    use_github_source=True, source_authorization=authorization,
                )

    def test_expired_provider_cursor_recovers_from_private_workspace_checkpoint(self):
        from datetime import datetime, timedelta, timezone
        from github_coding import make_public_source_authorization

        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        expired_created_at = (now - timedelta(hours=20, seconds=1)).isoformat()

        revision = "a" * 40
        source_files = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'source'\n",
            "scripts/check.py": "pass\n",
        }
        checkpoint_files = {
            **source_files,
            "chat.py": "def respond(): return 'already-applied host edit'\n",
        }
        checkpoint_id = "d" * 32
        history = [{
            "provider": "gemini",
            "model": "gemini-4-hydrogen",
            "summary": "A host edit was already applied and checkpointed.",
            "recent_actions": [{
                "operation": "replace", "path": "chat.py", "result": "changed",
            }],
            "provider_interaction_id": "interaction-before-interruption",
            "provider_interaction_created_at": expired_created_at,
            "provider_continuation_token": "unusable-cursor",
            "provider_continuation_pending": True,
        }]
        checkpoint = {
            "id": checkpoint_id, "issue": 167, "revision": revision,
            "files": checkpoint_files, "history": history,
        }
        authorization = make_public_source_authorization(revision, source_files)
        observed = {}
        store = SimpleNamespace(save=Mock())

        class CapturingAdapter:
            def __init__(self, api_key, **kwargs):
                observed["api_key"] = api_key
                observed["adapter_kwargs"] = kwargs

        def stage(number, stop, emit, *, initial, handoff, client_factory, **kwargs):
            observed["initial"] = initial
            observed["handoff"] = handoff
            client_factory()
            return {"status": "review", "reason": "checkpoint recovery fixture", "patch": ""}

        with (
            patch("gemini_hydrogen_free._utc_now", return_value=now),
            patch("github_coding.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED),
            patch("gemini_hydrogen_free.GeminiHydrogenFreeAdapter", CapturingAdapter),
            patch("coding_chain.fetch_issue", return_value={
                "number": 167, "title": "Fixture issue", "body": "Resume from checkpoint.",
            }),
        ):
            result = run_chain(
                167, threading.Event(), lambda *_args, **_kwargs: None,
                selections=[HYDROGEN], checkpoint_id=checkpoint_id, store=store,
                source=lambda: (revision, source_files),
                stage=stage, interval_for=lambda *_args: 1.0,
                use_github_source=True, authorized_checkpoint=checkpoint,
                source_authorization=authorization,
            )

        self.assertEqual(result["status"], "review")
        self.assertEqual(
            observed["initial"]["chat.py"],
            "def respond(): return 'already-applied host edit'\n",
            "Recovery must initialize from the latest persisted workspace, not the original source.",
        )
        self.assertEqual(observed["handoff"][0]["summary"],
                         "A host edit was already applied and checkpointed.")
        self.assertNotIn("provider_interaction_id", observed["handoff"][0])
        self.assertNotIn("provider_interaction_created_at", observed["handoff"][0])
        self.assertNotIn("provider_continuation_token", observed["handoff"][0])
        self.assertNotIn("provider_continuation_pending", observed["handoff"][0])
        self.assertIsNone(observed["adapter_kwargs"]["previous_interaction_id"])
        self.assertIsNone(observed["adapter_kwargs"]["continuation_token"])
        self.assertIsNone(observed["adapter_kwargs"]["previous_interaction_created_at"])
        persisted_history = store.save.call_args.args[-1]
        self.assertNotIn("provider_interaction_id", persisted_history[0])
        self.assertEqual(
            observed["initial"]["chat.py"],
            "def respond(): return 'already-applied host edit'\n",
        )
        self.assertEqual(
            checkpoint["files"]["chat.py"],
            "def respond(): return 'already-applied host edit'\n",
            "Checkpoint recovery must not replay or roll back the completed host edit.",
        )

    def test_hydrogen_resume_sanitizes_all_checkpoint_history_before_handoff_and_persistence(self):
        from datetime import datetime, timedelta, timezone
        from github_coding import make_public_source_authorization

        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(hours=2)).isoformat()
        expired = (now - timedelta(hours=20)).isoformat()
        future = (now + timedelta(seconds=1)).isoformat()
        revision = "a" * 40
        source_files = {
            "app.py": "from chat import respond\\n",
            "chat.py": "def respond(): return 'source'\\n",
            "scripts/check.py": "pass\\n",
        }
        checkpoint_files = {**source_files, "chat.py": "def respond(): return 'already-applied host edit'\\n"}
        def cursor(created, pending=True, token="cursor"):
            return {
                "provider": "gemini", "model": "gemini-4-hydrogen",
                "provider_interaction_id": "interaction-" + str(created),
                "provider_interaction_created_at": created,
                "provider_continuation_token": token,
                "provider_continuation_pending": pending,
            }
        history = [
            {"summary": "older expired pending", **cursor(expired)},
            {"summary": "earlier expired completed", **cursor(expired, False)},
            {"summary": "missing timestamp", "provider_interaction_id": "missing-time",
             "provider_continuation_pending": False, "provider_continuation_token": None},
            {"summary": "malformed timestamp", **cursor("not-a-timestamp")},
            {"summary": "naive timestamp", **cursor("2026-12-20T10:00:00")},
            {"summary": "future timestamp", **cursor(future)},
            {"summary": "exact cutoff", **cursor(expired)},
            {"summary": "missing continuation token", **cursor(fresh, False)},
            {"summary": "fresh completed", **cursor(fresh, False, token=None)},
            {"summary": "fresh pending", **cursor(fresh)},
        ]
        history[7].pop("provider_continuation_token")
        checkpoint = {"id": "d" * 32, "issue": 167, "revision": revision,
                      "files": checkpoint_files, "history": history}
        authorization = make_public_source_authorization(revision, source_files)
        observed = {}
        store = SimpleNamespace(save=Mock())

        class CapturingAdapter:
            def __init__(self, api_key, **kwargs):
                observed["adapter_kwargs"] = kwargs

        def stage(number, stop, emit, *, initial, handoff, client_factory, checkpoint, **kwargs):
            observed["initial"] = initial
            observed["handoff"] = handoff
            client_factory()
            checkpoint(revision, initial, {
                "provider": "gemini", "model": "gemini-4-hydrogen",
                "summary": "fresh stage checkpoint", "reason": "fixture",
            })
            return {"status": "review", "reason": "sanitization fixture", "patch": ""}

        with (
            patch("gemini_hydrogen_free._utc_now", return_value=now),
            patch("github_coding.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED),
            patch("gemini_hydrogen_free.GeminiHydrogenFreeAdapter", CapturingAdapter),
            patch("coding_chain.fetch_issue", return_value={
                "number": 167, "title": "Fixture issue", "body": "Resume from checkpoint.",
            }),
        ):
            result = run_chain(
                167, threading.Event(), lambda *_args, **_kwargs: None,
                selections=[HYDROGEN], checkpoint_id=checkpoint["id"], store=store,
                source=lambda: (revision, source_files), stage=stage,
                interval_for=lambda *_args: 1.0, use_github_source=True,
                authorized_checkpoint=checkpoint, source_authorization=authorization,
            )

        cursor_keys = {
            "provider_interaction_id", "provider_interaction_created_at",
            "provider_continuation_token", "provider_continuation_pending",
        }
        self.assertEqual(result["status"], "review")
        self.assertEqual(observed["initial"]["chat.py"], checkpoint_files["chat.py"])
        self.assertEqual(observed["adapter_kwargs"]["previous_interaction_id"],
                         history[-1]["provider_interaction_id"])
        self.assertEqual(observed["adapter_kwargs"]["continuation_token"], "cursor")
        self.assertEqual(observed["adapter_kwargs"]["previous_interaction_created_at"], fresh)
        initial_persisted = store.save.call_args_list[0].args[-1]
        for index in range(8):
            self.assertTrue(cursor_keys.isdisjoint(initial_persisted[index]),
                            (index, initial_persisted[index]))
        self.assertTrue(cursor_keys.isdisjoint(observed["handoff"][0]))
        self.assertEqual(observed["handoff"][1]["provider_interaction_id"],
                         history[-2]["provider_interaction_id"],
                         "Fresh completed Interaction metadata is retained but not resumed.")
        self.assertEqual(observed["handoff"][-1]["provider_interaction_id"],
                         history[-1]["provider_interaction_id"])
        self.assertGreaterEqual(store.save.call_count, 2)
        persisted = store.save.call_args_list[-1].args[-1]
        for record in persisted:
            if record.get("summary") in {
                "older expired pending", "earlier expired completed", "missing timestamp",
                "malformed timestamp", "naive timestamp", "future timestamp", "exact cutoff",
                "missing continuation token",
            }:
                self.assertTrue(cursor_keys.isdisjoint(record))
        self.assertEqual(store.save.call_args_list[0].args[3]["chat.py"], checkpoint_files["chat.py"])
        self.assertEqual(checkpoint["files"]["chat.py"], checkpoint_files["chat.py"])

    def test_cursor_component_adversarial_matrix_recovers_from_verified_checkpoint(self):
        from copy import deepcopy
        from datetime import datetime, timedelta, timezone
        from external_development import snapshot_version
        from github_coding import make_public_source_authorization

        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        fresh = (now - timedelta(hours=2)).isoformat()
        revision = "a" * 40
        source_files = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'source'\n",
            "scripts/check.py": "pass\n",
        }
        checkpoint_files = {
            **source_files,
            "chat.py": "def respond(): return 'already-applied host edit'\n",
        }
        cursor_fields = {
            "provider_interaction_id", "provider_interaction_created_at",
            "provider_continuation_token", "provider_continuation_pending",
        }
        cases = (
            ("C0", "bad\x01cursor"), ("DEL", "bad\x7f"),
            ("C1-start", "bad\x80"), ("C1-end", "bad\x9f"),
            ("empty", ""), ("over-limit", None), ("non-string", 17),
        )
        for component in ("provider_interaction_id", "provider_continuation_token"):
            maximum = 256 if component == "provider_interaction_id" else 8192
            for label, bad_value in cases:
                with self.subTest(component=component, case=label):
                    if label == "over-limit":
                        bad_value = "x" * (maximum + 1)
                    invalid_record = {
                        "provider": "gemini", "model": "gemini-4-hydrogen",
                        "summary": "Invalid historical provider cursor",
                        "unrelated_metadata": {"keep": True},
                        "recent_actions": [{
                            "operation": "replace", "path": "chat.py", "result": "changed",
                        }],
                        "provider_interaction_id": "historical-interaction",
                        "provider_interaction_created_at": fresh,
                        "provider_continuation_token": "historical-token",
                        "provider_continuation_pending": True,
                    }
                    invalid_record[component] = bad_value
                    completed = {
                        "provider": "gemini", "model": "gemini-4-hydrogen",
                        "summary": "Fresh completed Interaction remains audit evidence",
                        "provider_interaction_id": "completed-interaction",
                        "provider_interaction_created_at": fresh,
                        "provider_continuation_token": None,
                        "provider_continuation_pending": False,
                    }
                    pending = {
                        "provider": "gemini", "model": "gemini-4-hydrogen",
                        "summary": "Fresh valid pending Interaction remains resumable",
                        "provider_interaction_id": "interaction_opaque-123",
                        "provider_interaction_created_at": fresh,
                        "provider_continuation_token": "opaque.cursor-token_value/segment",
                        "provider_continuation_pending": True,
                    }
                    history = [invalid_record, completed, pending]
                    original_history = deepcopy(history)
                    checkpoint_id = "d" * 32
                    checkpoint = {
                        "id": checkpoint_id, "issue": 167, "revision": revision,
                        "files": checkpoint_files, "history": history,
                    }
                    authorization = make_public_source_authorization(revision, source_files)
                    observed = {}
                    events = []
                    store = SimpleNamespace(save=Mock(
                        side_effect=lambda *_args, **_kwargs: events.append("persist"),
                    ))

                    class CapturingAdapter:
                        def __init__(self, api_key, **kwargs):
                            observed["adapter_kwargs"] = kwargs

                    def stage(number, stop, emit, *, initial, handoff, client_factory,
                              checkpoint, **kwargs):
                        events.append("handoff")
                        observed["initial"] = initial
                        observed["handoff"] = handoff
                        client_factory()
                        return {"status": "review", "reason": "cursor recovery fixture", "patch": ""}

                    with (
                        patch("gemini_hydrogen_free._utc_now", return_value=now),
                        patch("github_coding.github_connected", return_value=True),
                        patch("github_coding.repository_is_public", return_value=True),
                        patch("providers.provider_key", return_value="fixture-key"),
                        patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED),
                        patch("gemini_hydrogen_free.GeminiHydrogenFreeAdapter", CapturingAdapter),
                                    patch("coding_chain.fetch_issue", return_value={
                            "number": 167, "title": "Fixture issue",
                            "body": "Resume from the verified workspace checkpoint.",
                        }),
                    ):
                        result = run_chain(
                            167, threading.Event(), lambda *_args, **_kwargs: None,
                            selections=[HYDROGEN], checkpoint_id=checkpoint_id, store=store,
                            source=lambda: (revision, source_files), stage=stage,
                            interval_for=lambda *_args: 1.0, use_github_source=True,
                            authorized_checkpoint=checkpoint,
                            authorized_checkpoint_version=snapshot_version(checkpoint_files),
                            source_authorization=authorization,
                        )

                    self.assertEqual(result["status"], "review")
                    self.assertEqual(observed["initial"]["chat.py"],
                                     "def respond(): return 'already-applied host edit'\n")
                    self.assertEqual(observed["handoff"][0]["summary"],
                                     "Invalid historical provider cursor")
                    self.assertTrue(cursor_fields.isdisjoint(observed["handoff"][0]))
                    self.assertEqual(observed["handoff"][0]["unrelated_metadata"], {"keep": True})
                    self.assertEqual(observed["handoff"][1]["provider_interaction_id"],
                                     "completed-interaction")
                    self.assertEqual(observed["adapter_kwargs"]["previous_interaction_id"],
                                     "interaction_opaque-123")
                    self.assertEqual(observed["adapter_kwargs"]["continuation_token"],
                                     "opaque.cursor-token_value/segment")
                    self.assertEqual(observed["adapter_kwargs"]["previous_interaction_created_at"], fresh)
                    self.assertEqual(store.save.call_count, 1)
                    self.assertEqual(events, ["persist", "handoff"],
                                     "Sanitized checkpoint history must be persisted before provider handoff.")
                    persisted = store.save.call_args.args[-1]
                    self.assertTrue(cursor_fields.isdisjoint(persisted[0]))
                    self.assertEqual(persisted[0]["unrelated_metadata"], {"keep": True})
                    self.assertEqual(checkpoint["files"], checkpoint_files)
                    self.assertEqual(checkpoint["history"], original_history,
                                     "The authorized checkpoint object must not be mutated.")

    def test_fresh_completed_interaction_cursor_is_not_reused_for_continuation(self):
        from datetime import datetime, timedelta, timezone
        from github_coding import make_public_source_authorization

        now = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
        created = (now - timedelta(hours=1)).isoformat()
        revision = "a" * 40
        source_files = {"app.py": "pass\\n", "chat.py": "pass\\n", "scripts/check.py": "pass\\n"}
        checkpoint = {
            "id": "e" * 32, "issue": 167, "revision": revision, "files": source_files,
            "history": [{"provider": "gemini", "model": "gemini-4-hydrogen",
                         "summary": "completed", "provider_interaction_id": "completed-id",
                         "provider_interaction_created_at": created,
                         "provider_continuation_pending": False}],
        }
        observed = {}
        class CapturingAdapter:
            def __init__(self, api_key, **kwargs): observed.update(kwargs)
        def stage(number, stop, emit, *, client_factory, **kwargs):
            client_factory()
            return {"status": "review", "reason": "fixture", "patch": ""}
        with (
            patch("gemini_hydrogen_free._utc_now", return_value=now),
            patch("github_coding.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_free_tier_model", return_value=VERIFIED),
            patch("gemini_hydrogen_free.GeminiHydrogenFreeAdapter", CapturingAdapter),
            patch("coding_chain.fetch_issue", return_value={"number": 167, "title": "x", "body": ""}),
        ):
            run_chain(167, threading.Event(), lambda *_a, **_k: None,
                      selections=[HYDROGEN], checkpoint_id=checkpoint["id"],
                      store=SimpleNamespace(save=Mock()), source=lambda: (revision, source_files),
                      stage=stage, interval_for=lambda *_a: 1.0, use_github_source=True,
                      authorized_checkpoint=checkpoint,
                      source_authorization=make_public_source_authorization(revision, source_files))
        self.assertIsNone(observed["previous_interaction_id"])
        self.assertIsNone(observed["continuation_token"])

    def test_sensitive_issue_text_is_rejected_before_source_retrieval(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="f" * 32,
            models=[HYDROGEN], use_github_source=True,
        )
        with (
            patch("coding_routes.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("coding_routes.github_fetch_issue", return_value={
                "title": "Investigate parser", "body": "AWS_SECRET_ACCESS_KEY=secret-value",
            }),
            patch("coding_routes.remote_source") as source,
        ):
            with self.assertRaisesRegex(CodingError, "secret or private key"):
                _start_snapshot(body)
        source.assert_not_called()

    def test_secret_bearing_public_source_is_rejected_before_start_authorization(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="c" * 32,
            models=[HYDROGEN], use_github_source=True,
        )
        with (
            patch("coding_routes.github_connected", return_value=True),
            patch("github_coding.repository_is_public", return_value=True),
            patch("coding_routes.github_fetch_issue", return_value={
                "title": "Public fixture repair", "body": "Fix the parser output.",
            }),
            patch("coding_routes.remote_source", return_value=(
                "a" * 40, {"app.py": "AWS_SECRET_ACCESS_KEY=secret-value\\n"}
            )),
        ):
            with self.assertRaisesRegex(CodingError, "secret or private key"):
                _start_snapshot(body)

    def test_normal_app_surface_cannot_authorize_hydrogen(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="a" * 32, models=[HYDROGEN],
        )
        with patch("coding_routes.local_request"):
            with self.assertRaises(HTTPException) as caught:
                authorize_start(request_on_surface(False), body)
        self.assertEqual(caught.exception.status_code, 403)

    def test_dedicated_surface_allows_canonical_hydrogen_without_paid_fields(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="b" * 32, models=[HYDROGEN],
        )
        self.assertNotIn("paid_approved", body.model_dump())
        self.assertNotIn("paid_budget_usd", body.model_dump())
        self.assertEqual(_validate_start(body, allow_hydrogen_free=True), [HYDROGEN])

    def test_hydrogen_rejects_workplace_memory_opt_in(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="c" * 32, models=[HYDROGEN],
            include_workplace_memory=True,
        )
        with self.assertRaisesRegex(HTTPException, "Workplace memory is disabled"):
            _validate_start(body, allow_hydrogen_free=True)

    def test_hydrogen_rejects_any_fallback_model(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="d" * 32,
            models=[HYDROGEN, {"provider": "groq", "model": "openai/gpt-oss-120b"}],
        )
        with self.assertRaisesRegex(HTTPException, "cannot include fallback"):
            _validate_start(body, allow_hydrogen_free=True)

    def test_provider_qualified_alias_cannot_be_substituted_into_openrouter(self):
        body = StartApprovalRequest(
            issue=167, approved=True, consent_id="e" * 32,
            models=[{"provider": "openrouter", "model": "google/gemini-4-hydrogen:free"}],
        )
        with self.assertRaisesRegex(HTTPException, "restricted to the eligible Gemini"):
            _validate_start(body, allow_hydrogen_free=True)


    def test_isolated_workspace_discloses_free_tier_boundary_with_current_branding(self):
        html = (Path(__file__).resolve().parents[1] / "static" / "coding.html").read_text()
        self.assertIn("<title>Frisbee — Developer Workspace</title>", html)
        self.assertIn("<code>Yang-128/frisbee</code>", html)
        self.assertNotIn("Yang-128/my-ai-agent", html)
        self.assertNotIn("Back to chat", html)
        disclosure = html.index("Gemini 4 Hydrogen standard text input and output are listed at $0 on Google's Free Tier.")
        approval = html.index('id="approved"')
        self.assertLess(disclosure, approval)
        self.assertIn("Cloud Billing disabled", html)
        self.assertIn("Google's model list; it does not query your Cloud Billing account", html)
        coding_js = (Path(__file__).resolve().parents[1] / "static" / "coding.js").read_text()
        self.assertIn("explicit Google terms acknowledgement required", coding_js)
        self.assertIn('model?.model === "gemini-4-hydrogen"', coding_js)
        self.assertIn("(18+)", html)
        self.assertIn("at least 18", coding_js)
        self.assertIn("not consumer use", html)
        self.assertIn("Cloud Billing disabled", html)
        self.assertIn("Default uses the first currently listed general Free Tier model. Hydrogen requires explicit selection.", html)
        self.assertIn("professional or business work", html)
        self.assertIn("professional or business purposes", coding_js)
        self.assertIn("never retries blindly or switches to a paid model", html)


if __name__ == "__main__":
    unittest.main()

"""Gemini 4 Hydrogen Free Tier and hidden legacy paid-path regressions."""
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from coding_chain import authorize, catalog, free_candidates, paid_candidates, run_chain
from coding_routes import StartApprovalRequest, authorize_start
from terminal_runner import CodingError


HYDROGEN = {
    "id": "gemini-4-hydrogen",
    "name": "Gemini 4 Hydrogen",
    "context_length": 1_048_576,
    "capabilities": {"text": True, "tools": True},
    "free_tier": True,
}


class GeminiHydrogenSelectionTests(unittest.TestCase):
    def test_free_candidates_include_hydrogen_only_from_exact_gemini_free_listing(self):
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("providers.discover_free_models", return_value=[HYDROGEN]),
        ):
            self.assertEqual(
                [item["model"] for item in free_candidates("gemini")],
                ["gemini-4-hydrogen"],
            )

    def test_free_candidates_require_published_free_tools_and_context(self):
        variants = [
            {**HYDROGEN, "free_tier": False},
            {**HYDROGEN, "capabilities": {"tools": False}},
            {**HYDROGEN, "context_length": 65_535},
        ]
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
        ):
            for model in variants:
                with patch("providers.discover_free_models", return_value=[model]):
                    self.assertEqual(free_candidates("gemini"), [])

    def test_provider_qualified_hydrogen_alias_is_never_a_free_candidate(self):
        alias = {
            **HYDROGEN,
            "id": "google/gemini-4-hydrogen:free",
            "free": True,
        }
        with (
            patch("providers.provider_enabled", return_value=True),
            patch("providers.provider_key", return_value="fixture-key"),
            patch("providers.discover_free_models", return_value=[alias]),
        ):
            self.assertEqual(free_candidates("openrouter"), [])

    def test_free_hydrogen_is_authorized_without_paid_approval(self):
        with patch("coding_chain.free_candidates", return_value=[{
            "provider": "gemini", "model": "gemini-4-hydrogen"
        }]):
            authorize({"provider": "gemini", "model": "gemini-4-hydrogen"})

    def test_catalog_never_exposes_a_paid_hydrogen_option(self):
        with (
            patch("coding_chain.free_candidates", return_value=[]),
            patch("coding_chain.SUPPORTED", ("gemini",)),
        ):
            result = catalog()
        self.assertEqual(result["models"], [])
        self.assertEqual(result["paid_models"], [])

    @patch("providers.get_available_models", return_value=[HYDROGEN])
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_legacy_paid_candidate_remains_available_for_future_reference(self, enabled, key, available):
        candidate = paid_candidates()
        self.assertEqual(candidate[0]["model"], "gemini-4-hydrogen")
        self.assertTrue(candidate[0]["paid"])
        available.assert_called_once_with("gemini", strict=True, include_hydrogen=True)

    def test_paid_hydrogen_legacy_path_requires_explicit_approval(self):
        with (
            patch("coding_chain.free_candidates", return_value=[]),
            patch("coding_chain.paid_candidates", return_value=[{"model": "gemini-4-hydrogen"}]),
        ):
            with self.assertRaisesRegex(CodingError, "not currently listed as free"):
                authorize({"provider": "gemini", "model": "gemini-4-hydrogen"})
            authorize({"provider": "gemini", "model": "gemini-4-hydrogen"}, allow_paid=True)

    def _authorize_hydrogen_start(self, *, approved=False, memory=False):
        body = StartApprovalRequest(
            issue=1,
            approved=True,
            consent_id="a" * 32,
            models=[{"provider": "gemini", "model": "gemini-4-hydrogen"}],
            include_workplace_memory=memory,
            hydrogen_free_data_approved=approved,
        )
        with (
            patch("coding_routes.local_request"),
            patch("coding_routes._start_snapshot", return_value=(
                {"source_kind": "local", "source_revision": "a" * 40,
                 "source_version": "workspace", "checkpoint_workspace_version": None,
                 "checkpoint_history_version": None},
                ("a" * 40, {"chat.py": "pass\n"}), None
            )),
            patch("coding_chain.free_candidates", return_value=[{
                "provider": "gemini", "model": "gemini-4-hydrogen"
            }]),
        ):
            return authorize_start(object(), body)

    def test_hydrogen_start_requires_explicit_google_free_tier_data_acknowledgement(self):
        with self.assertRaisesRegex(HTTPException, "data-use terms"):
            self._authorize_hydrogen_start(approved=False)

    def test_hydrogen_start_rejects_workplace_memory_even_with_acknowledgement(self):
        with self.assertRaisesRegex(HTTPException, "Workplace memory"):
            self._authorize_hydrogen_start(approved=True, memory=True)

    def test_hydrogen_start_accepts_free_tier_acknowledgement_without_paid_budget(self):
        result = self._authorize_hydrogen_start(approved=True)
        self.assertIn("authorization_id", result)

    def test_free_hydrogen_run_does_not_reserve_a_paid_budget(self):
        selection = {"provider": "gemini", "model": "gemini-4-hydrogen"}
        with (
            patch("coding_chain.free_candidates", return_value=[selection]),
            patch("gemini_hydrogen.HydrogenBudget", side_effect=AssertionError("paid budget must not be reserved")),
        ):
            result = run_chain(
                1, threading.Event(), lambda *args, **kwargs: None,
                selections=[selection], store=object(),
                source=lambda: ("a" * 40, {"chat.py": "pass\\n"}),
                stage=lambda *args, **kwargs: {"status": "review", "reason": "tests passed"},
                interval_for=lambda provider, model: 13,
                client=lambda provider: object(),
                hydrogen_free_data_approved=True,
                use_github_source=False,
            )
        self.assertEqual(result["status"], "review")
        self.assertNotIn("paid_budget", result)

    def test_page_orders_credentials_and_primary_workflow(self):
        root = Path(__file__).resolve().parents[1]
        page = (root / "static" / "coding.html").read_text(encoding="utf-8")
        script = (root / "static" / "coding.js").read_text(encoding="utf-8")
        self.assertLess(page.index('class="panel session-panel"'), page.index('id="github-connection"'))
        self.assertLess(page.index('id="api-development"'), page.index('id="external"'))
        self.assertIn('<details class="panel advanced-panel external-card" id="external">', page)
        self.assertNotIn('id="paid-approved"', page)
        self.assertNotIn('id="paid-budget-usd"', page)
        self.assertNotIn("result.paid_models", script)
        self.assertIn("Enter the local coding session token first.", script)

    def test_run_chain_enforces_free_tier_privacy_boundary(self):
        with patch("coding_chain.free_candidates", return_value=[{
            "provider": "gemini", "model": "gemini-4-hydrogen"
        }]):
            with self.assertRaisesRegex(CodingError, "Confirm Google's Gemini Free Tier"):
                run_chain(
                    1, threading.Event(), lambda *args, **kwargs: None,
                    selections=[{"provider": "gemini", "model": "gemini-4-hydrogen"}],
                    source=lambda: self.fail("Must reject before loading source"),
                    use_github_source=False,
                )
            with self.assertRaisesRegex(CodingError, "Workplace memory is disabled"):
                run_chain(
                    1, threading.Event(), lambda *args, **kwargs: None,
                    selections=[{"provider": "gemini", "model": "gemini-4-hydrogen"}],
                    source=lambda: self.fail("Must reject before loading source"),
                    include_workplace_memory=True,
                    hydrogen_free_data_approved=True,
                    use_github_source=False,
                )


if __name__ == "__main__":
    unittest.main()

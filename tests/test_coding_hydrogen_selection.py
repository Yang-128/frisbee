"""Security tests for Gemini 4 Hydrogen Free Tier developer selection."""
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from coding_chain import (
    SUPPORTED, authorize, catalog, free_candidates, hydrogen_free_candidate, run_chain,
)
from coding_routes import StartApprovalRequest, _start_snapshot, _validate_start, authorize_start
from gemini_hydrogen_free import ProjectVerification
from providers import is_developer_only_model
from terminal_runner import CodingError


HYDROGEN = {"provider": "gemini", "model": "gemini-4-hydrogen"}
VERIFIED = ProjectVerification(
    project_id="frisbee-hydrogen-free", project_number="123456789",
    model_available=True, billing_enabled=False, free_tier_operator_confirmed=True,
)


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

    @patch("gemini_hydrogen_free.verify_project", return_value=VERIFIED)
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_hydrogen_candidate_requires_verified_free_project(self, enabled, key, verify):
        candidate = hydrogen_free_candidate()
        self.assertEqual(candidate["model"], "gemini-4-hydrogen")
        self.assertEqual(candidate["provider"], "gemini")
        self.assertTrue(candidate["free_tier"])
        self.assertTrue(candidate["developer_only"])
        self.assertEqual(candidate["project_id"], VERIFIED.project_id)
        self.assertNotIn("paid", candidate)
        self.assertNotIn("input_usd_per_million", candidate)
        verify.assert_called_once_with("fixture-key")

    @patch("gemini_hydrogen_free.verify_project", side_effect=RuntimeError("billing unknown"))
    @patch("providers.provider_key", return_value="fixture-key")
    @patch("providers.provider_enabled", return_value=True)
    def test_candidate_is_unavailable_when_project_or_billing_is_unverified(self, enabled, key, verify):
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
        "developer_only": True, "project_id": VERIFIED.project_id,
    })
    def test_hydrogen_is_advertised_only_on_dedicated_catalog(self, candidate, free):
        result = catalog(allow_hydrogen_free=True)
        hydrogen = next(m for m in result["models"] if m["model"] == "gemini-4-hydrogen")
        self.assertTrue(hydrogen["developer_only"])
        self.assertEqual(hydrogen["quota"]["source"], "unknown")
        candidate.assert_called_once()

    def test_authorize_rechecks_exact_provider_model_and_project(self):
        with (
            patch("providers.provider_key", return_value="fixture-key"),
            patch("gemini_hydrogen_free.verify_project", return_value=VERIFIED) as verify,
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
        disclosure = html.index("Gemini 4 Hydrogen is Free Tier only in this isolated loopback developer service.")
        approval = html.index('id="approved"')
        self.assertLess(disclosure, approval)
        self.assertIn("no Cloud Billing association or prepayment", html)
        self.assertIn("professional or business development", html)
        self.assertIn("Paid Hydrogen and paid fallback are not enabled.", html)


if __name__ == "__main__":
    unittest.main()

"""Offline tests for the trusted GitHub coding broker."""
import base64
import unittest
from unittest.mock import MagicMock, patch
import httpx
import github_coding
from terminal_runner import CodingError


class GitHubBrokerTests(unittest.TestCase):
    def test_client_rejects_arbitrary_urls_and_non_repo_paths(self):
        with github_coding.GitHubAPI("x" * 40) as api:
            for path in ("https://evil.example/repos/a/b", "//evil.example/x", "/user"):
                with self.assertRaises(CodingError):
                    api.request("GET", path)

    def test_client_does_not_follow_redirects(self):
        def handler(request):
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaises(CodingError):
                api.request("GET", "/repos/Yang-128/my-ai-agent")

    def test_remote_source_pins_commit_and_filters_unsafe_paths(self):
        content = "print('ok')\n"
        encoded = base64.b64encode(content.encode()).decode()
        def handler(request):
            path = request.url.path
            if path.endswith("/repos/Yang-128/my-ai-agent"):
                return httpx.Response(200, json={"full_name": github_coding.REPOSITORY, "default_branch": "main"})
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": "a" * 40}})
            if path.endswith("/git/commits/" + "a" * 40):
                return httpx.Response(200, json={"sha": "a" * 40, "tree": {"sha": "b" * 40}})
            if path.endswith("/git/trees/" + "b" * 40):
                return httpx.Response(200, json={"truncated": False, "tree": [
                    {"path": "app.py", "mode": "100644", "type": "blob", "sha": "c" * 40, "size": len(content)},
                    {"path": "chat.py", "mode": "100644", "type": "blob", "sha": "d" * 40, "size": len(content)},
                    {"path": "scripts/check.py", "mode": "100644", "type": "blob", "sha": "e" * 40, "size": len(content)},
                    {"path": ".env", "mode": "100644", "type": "blob", "sha": "f" * 40, "size": 6},
                ]})
            if path.endswith("/git/blobs/" + "c" * 40) or path.endswith("/git/blobs/" + "d" * 40) or path.endswith("/git/blobs/" + "e" * 40):
                return httpx.Response(200, json={"encoding": "base64", "content": encoded})
            return httpx.Response(404, json={"message": "not found"})
        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            revision, files = github_coding.remote_source(api=api)
        self.assertEqual(revision, "a" * 40)
        self.assertEqual(set(files), {"app.py", "chat.py", "scripts/check.py"})
        self.assertNotIn(".env", files)

    def publication(self, verification, *, issue=123, branch=None, parent=None):
        base = "a" * 40
        commit = "b" * 40
        return {
            "checkpoint_id": "c" * 32,
            "issue": issue,
            "branch": branch or f"agent/issue-{issue}-deadbeef",
            "commit_sha": commit,
            "base_sha": base,
            "verification": verification,
        }, base, commit, parent or base

    class FakeAPI:
        def __init__(self, base, commit, parent=None):
            self.base = base
            self.commit_sha = commit
            self.parent = parent or base
            self.pr_payload = None
            self.existing_prs = []
            self.requests = []

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def repository(self):
            return {"default_branch": "main"}

        def ref(self, branch):
            return self.commit_sha

        def commit(self, revision):
            return {"sha": revision, "tree": {"sha": "d" * 40},
                    "parents": [{"sha": self.parent}]}

        def issue(self, number):
            return {"number": number, "title": "Fixture issue"}

        def request(self, method, path, payload=None, **kwargs):
            self.requests.append((method, path, payload))
            if method == "GET":
                return self.existing_prs
            self.pr_payload = payload
            return {"number": 9, "html_url": "https://github.com/Yang-128/my-ai-agent/pull/9",
                    "state": "open", "draft": True}

    def test_draft_pr_body_reports_each_recorded_verification_state(self):
        cases = [
            ({"status": "passed", "exit_code": 0}, "PASSED (exit code 0"),
            ({"status": "failed", "exit_code": 2}, "FAILED (exit code 2"),
            ({"status": "unavailable", "exit_code": None}, "UNAVAILABLE (no valid result"),
        ]
        for verification, expected in cases:
            with self.subTest(verification=verification):
                publication, base, commit, parent = self.publication(verification)
                api = self.FakeAPI(base, commit, parent)
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    result = github_coding.open_pull_request(123, publication, "A reviewed change")
                self.assertEqual(result["number"], 9)
                self.assertTrue(result["draft"])
                body = api.pr_payload["body"]
                self.assertIn(expected, body)
                self.assertIn("CI must be rerun and the pull request reviewed before merging.", body)
                self.assertNotIn("Standard checks passed in the isolated workflow", body)
                self.assertTrue(api.pr_payload["draft"])

    def test_draft_pr_reuses_existing_pull_request_for_exact_branch_and_commit(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [{
            "number": 27, "html_url": "https://github.com/Yang-128/my-ai-agent/pull/27",
            "state": "open", "draft": True,
            "head": {"ref": publication["branch"], "sha": publication["commit_sha"],
                     "repo": {"full_name": github_coding.REPOSITORY}},
            "base": {"ref": "main"},
        }]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertEqual(result["number"], 27)
        self.assertEqual(result["url"], api.existing_prs[0]["html_url"])
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_does_not_reuse_existing_entry_with_different_commit(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [{
            "number": 27, "html_url": "https://github.com/Yang-128/my-ai-agent/pull/27",
            "state": "open", "draft": True,
            "head": {"ref": publication["branch"], "sha": "f" * 40,
                     "repo": {"full_name": github_coding.REPOSITORY}},
            "base": {"ref": "main"},
        }]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertEqual(result["number"], 9)
        self.assertIsNotNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET", "POST"])

    def test_draft_pr_rejects_issue_branch_and_commit_parent_mismatch(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        with patch("github_coding._saved_token", return_value="fixture-token"):
            with self.assertRaises(CodingError):
                github_coding.open_pull_request(124, publication)

        bad_branch = dict(publication, branch="agent/issue-124-deadbeef")
        with patch("github_coding._saved_token", return_value="fixture-token"):
            with self.assertRaises(CodingError):
                github_coding.open_pull_request(123, bad_branch)

        api = self.FakeAPI(base, commit, "e" * 40)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "not based on this checkpoint"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)

        branch_api = self.FakeAPI(base, "f" * 40, parent)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=branch_api):
            with self.assertRaisesRegex(CodingError, "published branch changed"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(branch_api.pr_payload)

        mismatched_commit_api = self.FakeAPI(base, commit, parent)
        mismatched_commit_api.commit = lambda revision: {
            "sha": "f" * 40, "parents": [{"sha": base}],
        }
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=mismatched_commit_api):
            with self.assertRaisesRegex(CodingError, "does not match the published branch revision"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(mismatched_commit_api.pr_payload)

    def test_draft_pr_rejects_inconsistent_publication_verification_metadata(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 1})
        api = self.FakeAPI(base, commit, parent)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaises(CodingError):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)


    def test_connect_github_maps_keychain_save_failure_to_fixed_error(self):
        secret = "ghp_fixture_github_token_that_must_not_be_echoed_123456"
        api = MagicMock()
        api.__enter__.return_value = api
        api.repository.return_value = {
            "full_name": github_coding.REPOSITORY,
            "default_branch": "main",
            "private": True,
        }
        with (
            patch("github_coding.keychain_supported", return_value=True),
            patch("github_coding.GitHubAPI", return_value=api),
            patch("github_coding.save_saved_credential",
                  side_effect=github_coding.KeychainError(secret)),
        ):
            with self.assertRaises(CodingError) as caught:
                github_coding.connect_github(secret)
        self.assertEqual(
            str(caught.exception),
            "Could not save the GitHub token to macOS Keychain.",
        )
        self.assertNotIn(secret, str(caught.exception))
        self.assertTrue(caught.exception.__suppress_context__)

if __name__ == "__main__":
    unittest.main()

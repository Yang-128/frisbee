"""Offline tests for the trusted GitHub coding broker."""
import base64
import unittest
from unittest.mock import MagicMock, patch
import httpx
import github_coding
from terminal_runner import CodingError


class PublicationRaceAPI:
    """Mutable offline GitHub fixture for publication-boundary race tests."""

    def __init__(self):
        import hashlib

        self.base = "a" * 40
        self.default_branch = "main"
        self.base_ref = self.base
        self.base_tree = "b" * 40
        self.published_tree = "d" * 40
        self.published_commit = "e" * 40
        self.branches = {}
        self.blobs = {}
        self.trees = {}
        self.commits = {
            self.base: {"sha": self.base, "tree": {"sha": self.base_tree}, "parents": []}
        }
        self.requests = []
        self.on_prepare = {}
        self.on_blob_read = None
        self.on_ref_created = None
        self.raise_after_ref_create = False
        self.blob_read_count = 0
        original = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
            ".env": "TOKEN=fixture-secret\n",
        }
        entries = []
        for path, content in original.items():
            sha = hashlib.sha1(content.encode()).hexdigest()
            self.blobs[sha] = content
            entries.append({"path": path, "type": "blob", "mode": "100644",
                            "sha": sha, "size": len(content.encode())})
        self.trees[self.base_tree] = entries

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def repository(self):
        self.repository_calls = getattr(self, "repository_calls", 0) + 1; getattr(self, "on_repository", lambda *_: None)(self, self.repository_calls); return {"default_branch": self.default_branch}

    def ref(self, branch):
        result = self.base_ref if branch == "main" else self.branches.get(branch)
        callback = getattr(self, "on_ref", None)
        if callback:
            callback(self, branch, result)
        return result

    def ref_optional(self, branch):
        result = self.branches.get(branch)
        callback = getattr(self, "on_ref_optional", None)
        if callback:
            callback(self, branch, result)
        return result

    def commit(self, revision):
        if revision not in self.commits:
            raise CodingError("GitHub resource not found or not accessible to this token.")
        return self.commits[revision]

    def tree(self, tree_sha):
        return list(self.trees[tree_sha])

    def blob(self, sha, size):
        self.blob_read_count += 1
        if self.on_blob_read:
            self.on_blob_read(self)
        return self.blobs[sha]

    def _prepare(self, stage):
        callback = self.on_prepare.pop(stage, None)
        if callback:
            callback(self)

    def request(self, method, path, payload=None, **kwargs):
        import base64
        import hashlib

        self.requests.append((method, path, payload))
        if path.endswith("/git/blobs"):
            content = base64.b64decode(payload["content"]).decode("utf-8")
            sha = hashlib.sha1(content.encode()).hexdigest()
            self.blobs[sha] = content
            self._prepare("blob")
            return {"sha": sha}
        if path.endswith("/git/trees"):
            current = {entry["path"]: dict(entry) for entry in self.trees[payload["base_tree"]]}
            for entry in payload["tree"]:
                if entry["sha"] is None:
                    current.pop(entry["path"], None)
                else:
                    current[entry["path"]] = {
                        **entry, "size": len(self.blobs[entry["sha"]].encode("utf-8"))
                    }
            self.trees[self.published_tree] = list(current.values())
            self._prepare("tree")
            return {"sha": self.published_tree}
        if path.endswith("/git/commits"):
            self.commits[self.published_commit] = {
                "sha": self.published_commit,
                "tree": {"sha": payload["tree"]},
                "parents": [{"sha": payload["parents"][0]}],
            }
            self._prepare("commit")
            return {"sha": self.published_commit}
        if path.endswith("/git/refs"):
            branch = payload["ref"].removeprefix("refs/heads/")
            self.branches[branch] = payload["sha"]
            if self.on_ref_created:
                self.on_ref_created(self, branch, payload["sha"])
            if self.raise_after_ref_create:
                raise CodingError("Simulated connection loss after GitHub created the ref.")
            return {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
        raise AssertionError(f"Unexpected GitHub API request: {method} {path}")


class GitHubBrokerTests(unittest.TestCase):
    def test_client_rejects_arbitrary_urls_and_non_repo_paths(self):
        with github_coding.GitHubAPI("x" * 40) as api:
            for path in ("https://evil.example/repos/a/b", "//evil.example/x", "/user"):
                with self.assertRaises(CodingError):
                    api.request("GET", path)

    def test_git_tree_and_blob_ids_reject_malformed_values_before_network(self):
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            return httpx.Response(404, json={"message": "not found"})

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            for sha in ("../other/repo", "a" * 39, "g" * 40, "a" * 40 + "/../../x", "%2e%2e", "x" * 64, "g" * 64):
                with self.subTest(kind="tree", sha=sha), self.assertRaises(CodingError):
                    api.tree(sha)
                with self.subTest(kind="blob", sha=sha), self.assertRaises(CodingError):
                    api.blob(sha, 1)
            for size in (-1, True, "1", github_coding.MAX_FILE_BYTES + 1):
                with self.subTest(size=size), self.assertRaises(CodingError):
                    api.blob("a" * 40, size)
        self.assertEqual(requested_urls, [], "Malformed identifiers must be rejected before an HTTP request.")

    def test_authenticated_request_rejects_dot_segment_and_encoded_url_traversal(self):
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            return httpx.Response(200, json={})

        paths = (
            f"/repos/{github_coding.REPOSITORY}/git/trees/../other/repo",
            f"/repos/{github_coding.REPOSITORY}/git/trees/%2e%2e/other/repo",
            f"/repos/{github_coding.REPOSITORY}/git/trees/%252e%252e/other/repo",
            f"/repos/{github_coding.REPOSITORY}/git/trees/%2E%2E%2fother",
            f"/repos/{github_coding.REPOSITORY}/git/trees/" + chr(92) + chr(92) + "other",
        )
        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            for path in paths:
                with self.subTest(path=path), self.assertRaises(CodingError):
                    api.request("GET", path)
        self.assertEqual(
            requested_urls, [],
            "No normalized or encoded traversal path may reach the authorized transport.",
        )

    def test_tree_response_sha_must_match_requested_object(self):
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            return httpx.Response(200, json={
                "sha": "b" * 40, "truncated": False, "tree": [],
            })

        expected_url = f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}/git/trees/" + "a" * 40 + "?recursive=1"
        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api, self.assertRaises(CodingError):
            api.tree("a" * 40)
        self.assertEqual(requested_urls, [expected_url])

    def test_blob_response_sha_size_and_git_content_hash_are_verified(self):
        import hashlib

        raw = b"trusted source\n"
        expected_sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        wrong_sha = "b" * 40
        invalid_utf8 = b"\xff"
        invalid_utf8_sha = hashlib.sha1(b"blob 1\0" + invalid_utf8).hexdigest()

        cases = (
            ("mismatched SHA", expected_sha, {
                "sha": wrong_sha, "size": len(raw), "content": base64.b64encode(raw).decode(),
            }, len(raw)),
            ("mismatched size", expected_sha, {
                "sha": expected_sha, "size": len(raw) + 1, "content": base64.b64encode(raw).decode(),
            }, len(raw)),
            ("tampered bytes", expected_sha, {
                "sha": expected_sha, "size": len(raw),
                "content": base64.b64encode(b"X" + raw[1:]).decode(),
            }, len(raw)),
            ("invalid base64", expected_sha, {
                "sha": expected_sha, "size": len(raw), "content": "not base64!",
            }, len(raw)),
            ("invalid UTF-8", invalid_utf8_sha, {
                "sha": invalid_utf8_sha, "size": 1, "content": base64.b64encode(invalid_utf8).decode(),
            }, 1),
        )
        for label, requested_sha, result, expected_size in cases:
            requested_urls = []

            def handler(request, result=result):
                requested_urls.append(str(request.url))
                return httpx.Response(200, json={
                    "sha": result["sha"], "size": result["size"],
                    "encoding": "base64", "content": result["content"],
                })

            expected_url = f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}/git/blobs/{requested_sha}"
            with self.subTest(case=label):
                with github_coding.GitHubAPI(
                    "x" * 40, transport=httpx.MockTransport(handler),
                ) as api, self.assertRaises(CodingError):
                    api.blob(requested_sha, expected_size)
                self.assertEqual(requested_urls, [expected_url])

    def test_valid_blob_request_uses_exact_repository_url_and_returns_verified_utf8(self):
        import hashlib

        raw = "valid source ✓\n".encode()
        sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        encoded = base64.b64encode(raw).decode()
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            return httpx.Response(200, json={
                "sha": sha, "size": len(raw), "encoding": "base64",
                "content": encoded,
            })

        expected_url = f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}/git/blobs/{sha}"
        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            self.assertEqual(api.blob(sha, len(raw)), raw.decode())
        self.assertEqual(requested_urls, [expected_url])

    def test_sha256_blob_request_verifies_content_and_rejects_tampering(self):
        import hashlib

        raw = "SHA-256 source ✓\n".encode("utf-8")
        object_header = b"blob " + str(len(raw)).encode("ascii") + b"\0"
        expected_sha = hashlib.sha256(object_header + raw).hexdigest()
        tampered = raw[:-1] + (b"!" if raw[-1:] != b"!" else b"?")
        payload = {
            "sha": expected_sha,
            "size": len(raw),
            "encoding": "base64",
            "content": base64.b64encode(raw).decode("ascii"),
        }
        requested_urls = []
        expected_url = (
            f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}"
            f"/git/blobs/{expected_sha}"
        )
        transport = httpx.MockTransport(
            lambda request: (
                requested_urls.append(str(request.url))
                or httpx.Response(200, json=payload)
            )
        )

        with github_coding.GitHubAPI("x" * 40, transport=transport) as api:
            self.assertEqual(api.blob(expected_sha, len(raw)), raw.decode("utf-8"))
            self.assertEqual(requested_urls, [expected_url])

            requested_urls.clear()
            payload["content"] = base64.b64encode(tampered).decode("ascii")
            with self.assertRaises(CodingError):
                api.blob(expected_sha, len(raw))
            self.assertEqual(requested_urls, [expected_url])

    def test_client_does_not_follow_redirects(self):
        def handler(request):
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaises(CodingError):
                api.request("GET", f"/repos/{github_coding.REPOSITORY}")

    def test_remote_source_pins_commit_and_filters_unsafe_paths(self):
        import hashlib

        content = "print('ok')\n"
        raw = content.encode()
        encoded = base64.b64encode(raw).decode()
        blob_sha = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            path = request.url.path
            if path.endswith("/repos/" + github_coding.REPOSITORY):
                return httpx.Response(200, json={
                    "full_name": github_coding.REPOSITORY,
                    "private": False, "visibility": "public",
                    "default_branch": "main",
                })
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": "a" * 40}})
            if path.endswith("/git/commits/" + "a" * 40):
                return httpx.Response(200, json={"sha": "a" * 40, "tree": {"sha": "b" * 40}})
            if path.endswith("/git/trees/" + "b" * 40):
                return httpx.Response(200, json={"sha": "b" * 40, "truncated": False, "tree": [
                    {"path": "app.py", "mode": "100644", "type": "blob", "sha": blob_sha, "size": len(raw)},
                    {"path": "chat.py", "mode": "100644", "type": "blob", "sha": blob_sha, "size": len(raw)},
                    {"path": "scripts/check.py", "mode": "100644", "type": "blob", "sha": blob_sha, "size": len(raw)},
                    {"path": ".env", "mode": "100644", "type": "blob", "sha": "f" * 40, "size": 6},
                ]})
            if path.endswith("/git/blobs/" + blob_sha):
                return httpx.Response(200, json={
                    "sha": blob_sha, "size": len(raw), "encoding": "base64",
                    "content": encoded,
                })
            return httpx.Response(404, json={"message": "not found"})

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            revision, files = github_coding.remote_source(api=api)
        self.assertEqual(revision, "a" * 40)
        self.assertEqual(set(files), {"app.py", "chat.py", "scripts/check.py"})
        self.assertNotIn(".env", files)
        repo_prefix = f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}"
        self.assertTrue(all(
            url == repo_prefix or url.startswith(repo_prefix + "/")
            for url in requested_urls
        ))
        self.assertEqual(requested_urls.count(
            f"{repo_prefix}/git/blobs/{blob_sha}"
        ), 3)

    def test_remote_source_rejects_tampered_blob_before_returning_snapshot(self):
        import hashlib

        expected = b"print('good')\n"
        tampered = b"print('evil')\n"
        self.assertEqual(len(expected), len(tampered))
        blob_sha = hashlib.sha1(
            b"blob " + str(len(expected)).encode() + b"\0" + expected
        ).hexdigest()
        requested_urls = []

        def handler(request):
            requested_urls.append(str(request.url))
            path = request.url.path
            if path.endswith("/repos/" + github_coding.REPOSITORY):
                return httpx.Response(200, json={
                    "full_name": github_coding.REPOSITORY,
                    "private": False, "visibility": "public",
                    "default_branch": "main",
                })
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": "a" * 40}})
            if path.endswith("/git/commits/" + "a" * 40):
                return httpx.Response(200, json={
                    "sha": "a" * 40, "tree": {"sha": "b" * 40},
                })
            if path.endswith("/git/trees/" + "b" * 40):
                return httpx.Response(200, json={
                    "sha": "b" * 40, "truncated": False, "tree": [
                        {"path": path, "mode": "100644", "type": "blob",
                         "sha": blob_sha, "size": len(expected)}
                        for path in ("app.py", "chat.py", "scripts/check.py")
                    ],
                })
            if path.endswith("/git/blobs/" + blob_sha):
                # GitHub claims the expected identity and size, but returns
                # different bytes. The Git-object hash must reject them.
                return httpx.Response(200, json={
                    "sha": blob_sha, "size": len(expected), "encoding": "base64",
                    "content": base64.b64encode(tampered).decode(),
                })
            return httpx.Response(404, json={"message": "not found"})

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api, self.assertRaises(CodingError):
            github_coding.remote_source(api=api)

        repo_prefix = f"{github_coding.API_BASE}/repos/{github_coding.REPOSITORY}"
        self.assertTrue(all(
            url == repo_prefix or url.startswith(repo_prefix + "/")
            for url in requested_urls
        ))
        self.assertEqual(
            requested_urls.count(f"{repo_prefix}/git/blobs/{blob_sha}"), 1,
        )

    def test_authenticated_repository_visibility_fails_closed_before_refs_trees_or_blobs(self):
        cases = [
            {"private": True, "visibility": "private"},
            {"visibility": "public"},
            {"private": "false", "visibility": "public"},
            {"private": False},
            {"private": False, "visibility": ["public"]},
            {"private": None, "visibility": "public"},
            {"private": True, "visibility": "public"},
            {"private": False, "visibility": "private"},
        ]
        for visibility_fields in cases:
            with self.subTest(metadata=visibility_fields):
                requests = []
                def handler(request):
                    requests.append(request.url.path)
                    return httpx.Response(200, json={
                        "full_name": github_coding.REPOSITORY,
                        "default_branch": "main",
                        **visibility_fields,
                    })
                with github_coding.GitHubAPI(
                    "x" * 40, transport=httpx.MockTransport(handler),
                ) as api:
                    with self.assertRaises(CodingError):
                        github_coding.remote_source(api=api, require_public=True)
                self.assertEqual(
                    requests, ["/repos/" + github_coding.REPOSITORY],
                    "Visibility failure must occur before any ref, tree or blob retrieval.",
                )

    def test_generic_repository_reader_preserves_verified_private_repo_support(self):
        def handler(_request):
            return httpx.Response(200, json={
                "full_name": github_coding.REPOSITORY,
                "private": True, "visibility": "private",
                "default_branch": "main",
            })
        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            repository = api.repository()
            self.assertIs(repository["private"], True)
            self.assertEqual(repository["visibility"], "private")
            with self.assertRaises(CodingError):
                api.public_repository()

    def test_public_source_authorization_binds_exact_repository_revision_and_snapshot(self):
        files = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'public'\n",
            "scripts/check.py": "pass\n",
        }
        revision = "a" * 40
        authorization = github_coding.make_public_source_authorization(revision, files)
        self.assertTrue(github_coding.verify_public_source_authorization(
            authorization, revision, files,
        ))
        with self.assertRaises(CodingError):
            github_coding.verify_public_source_authorization(
                authorization, revision, {**files, "chat.py": "changed\n"},
            )
        with self.assertRaises(CodingError):
            github_coding.verify_public_source_authorization(
                {**authorization, "repository": "attacker/frisbee"}, revision, files,
            )
        with self.assertRaises(CodingError):
            github_coding.verify_public_source_authorization(
                authorization, "b" * 40, files,
            )

    def test_dispatch_verification_rechecks_authenticated_visibility_and_pinned_commit(self):
        files = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'public'\n",
            "scripts/check.py": "pass\n",
        }
        revision = "a" * 40
        authorization = github_coding.make_public_source_authorization(revision, files)

        class CurrentRepository:
            def __init__(self, private=False):
                self.private = private
                self.repository_calls = 0
                self.commit_calls = []
            def __enter__(self):
                return self
            def __exit__(self, *_):
                return None
            def repository(self):
                return {
                    "full_name": github_coding.REPOSITORY,
                    "private": self.private,
                    "visibility": "private" if self.private else "public",
                }
            def public_repository(self):
                self.repository_calls += 1
                repository = self.repository()
                if repository["private"] is not False or repository["visibility"] != "public":
                    raise CodingError("repository is not public")
                return repository
            def commit(self, sha):
                self.commit_calls.append(sha)
                return {"sha": revision}

        current = CurrentRepository()
        with (
            patch("github_coding._saved_token", return_value="fresh-token"),
            patch("github_coding.GitHubAPI", return_value=current),
        ):
            self.assertTrue(github_coding.verify_public_source_authorization(
                authorization, revision, files, verify_host=True,
            ))
        self.assertEqual(current.repository_calls, 1)
        self.assertEqual(current.commit_calls, [revision])

        current_private = CurrentRepository(private=True)
        with (
            patch("github_coding._saved_token", return_value="fresh-token"),
            patch("github_coding.GitHubAPI", return_value=current_private),
            self.assertRaises(CodingError),
        ):
            github_coding.verify_public_source_authorization(
                authorization, revision, files, verify_host=True,
            )

        with (
            patch("github_coding._saved_token", return_value=None),
            self.assertRaises(CodingError),
        ):
            github_coding.verify_public_source_authorization(
                authorization, revision, files, verify_host=True,
            )

    def publication(self, verification, *, issue=123, branch=None, parent=None):
        base = "a" * 40
        commit = "b" * 40
        return {
            "checkpoint_id": "c" * 32,
            "issue": issue,
            "branch": branch or f"agent/issue-{issue}-deadbeef",
            "commit_sha": commit,
            "base_sha": base,
            "base_branch": "main",
            "base_branch_sha": base,
            "source_revision": base,
            "verification": verification,
        }, base, commit, parent or base

    def matching_pr(self, publication, *, number=27, **overrides):
        value = {
            "number": number,
            "html_url": f"https://github.com/{github_coding.REPOSITORY}/pull/{number}",
            "state": "open",
            "draft": True,
            "merged": False,
            "merged_at": None,
            "head": {
                "ref": publication["branch"], "sha": publication["commit_sha"],
                "repo": {"full_name": github_coding.REPOSITORY},
            },
            "base": {
                "ref": publication["base_branch"], "sha": publication["base_branch_sha"],
                "repo": {"full_name": github_coding.REPOSITORY},
            },
        }
        value.update(overrides)
        return value

    def publish_fixture(self, api):
        before = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
        }
        after = {**before, "chat.py": "def respond(): return 'updated'\n"}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            return github_coding.publish_snapshot(
                123, api.base, after, approved_base_branch="main", approved_base_sha=api.base,
            )

    class FakeAPI:
        def __init__(self, base, commit, parent=None):
            self.base = base
            self.base_ref = base
            self.default_branch = "main"
            self.commit_sha = commit
            self.parent = parent or base
            self.pr_payload = None
            self.existing_prs = []
            self.existing_pr_pages = None
            self.on_pr_create = None
            self.on_pr_get = None
            self.raise_after_pr_create = False
            self.requests = []

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def repository(self):
            return {"default_branch": self.default_branch}

        def ref(self, branch):
            result = self.base_ref if branch == self.default_branch else self.commit_sha; getattr(self, "on_ref", lambda *_: None)(self, branch); return result

        def commit(self, revision):
            return {"sha": revision, "tree": {"sha": "d" * 40},
                    "parents": [{"sha": self.parent}]}

        def issue(self, number):
            return {"number": number, "title": "Fixture issue"}

        def request(self, method, path, payload=None, **kwargs):
            self.requests.append((method, path, payload))
            if method == "GET" and "/pulls/" in path and "?" not in path:
                item = next(item for item in (self.existing_prs + [candidate for page in (self.existing_pr_pages or {}).values() for candidate in page]) if item["number"] == int(path.rsplit("/", 1)[1]))
                if self.on_pr_get:
                    self.on_pr_get(self, item)
                return item
            if method == "GET":
                if self.existing_pr_pages is not None:
                    page = int(path.rsplit("page=", 1)[1])
                    return self.existing_pr_pages.get(page, [])
                return self.existing_prs
            self.pr_payload = payload
            if self.on_pr_create:
                self.on_pr_create(self)
            if self.raise_after_pr_create:
                raise CodingError("Simulated connection loss after GitHub created the draft PR.")
            return self.existing_prs.append({
                "number": 9, "html_url": f"https://github.com/{github_coding.REPOSITORY}/pull/9",
                "state": "open", "draft": True, "merged": False, "merged_at": None,
                "head": {"ref": payload["head"], "sha": self.commit_sha,
                         "repo": {"full_name": github_coding.REPOSITORY}},
                "base": {"ref": payload["base"], "sha": self.base_ref,
                         "repo": {"full_name": github_coding.REPOSITORY}},
            }) or self.existing_prs[-1]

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

    def test_publish_reuses_the_deterministic_branch_for_an_unchanged_snapshot(self):
        import hashlib

        class PublishingAPI:
            def __init__(self):
                self.base = "a" * 40
                self.default_branch = "main"
                self.base_ref = self.base
                self.base_tree = "b" * 40
                self.published_tree = "d" * 40
                self.published_commit = "e" * 40
                self.branches = {}
                self.blobs = {}
                self.trees = {}
                self.commits = {
                    self.base: {"sha": self.base, "tree": {"sha": self.base_tree}, "parents": []}
                }
                self.requests = []
                original = {
                    "app.py": "from chat import respond\n",
                    "chat.py": "def respond(): return 'base'\n",
                    "scripts/check.py": "pass\n",
                    ".env": "TOKEN=fixture-secret\n",
                }
                entries = []
                for path, content in original.items():
                    sha = hashlib.sha1(content.encode()).hexdigest()
                    self.blobs[sha] = content
                    entries.append({"path": path, "type": "blob", "mode": "100644",
                                    "sha": sha, "size": len(content.encode())})
                self.trees[self.base_tree] = entries

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def repository(self):
                return {"default_branch": self.default_branch}

            def ref(self, branch):
                return self.base_ref if branch == "main" else self.branches.get(branch)

            def ref_optional(self, branch):
                return self.branches.get(branch)

            def commit(self, revision):
                return self.commits[revision]

            def tree(self, tree_sha):
                return list(self.trees[tree_sha])

            def blob(self, sha, size):
                return self.blobs[sha]

            def request(self, method, path, payload=None, **kwargs):
                self.requests.append((method, path, payload))
                if path.endswith("/git/blobs"):
                    import base64
                    content = base64.b64decode(payload["content"]).decode("utf-8")
                    sha = hashlib.sha1(content.encode()).hexdigest()
                    self.blobs[sha] = content
                    return {"sha": sha}
                if path.endswith("/git/trees"):
                    current = {entry["path"]: dict(entry)
                               for entry in self.trees[payload["base_tree"]]}
                    for entry in payload["tree"]:
                        if entry["sha"] is None:
                            current.pop(entry["path"], None)
                        else:
                            current[entry["path"]] = {
                                **entry, "size": len(self.blobs[entry["sha"]].encode("utf-8"))
                            }
                    self.trees[self.published_tree] = list(current.values())
                    return {"sha": self.published_tree}
                if path.endswith("/git/commits"):
                    self.commits[self.published_commit] = {
                        "sha": self.published_commit,
                        "tree": {"sha": payload["tree"]},
                        "parents": [{"sha": payload["parents"][0]}],
                    }
                    return {"sha": self.published_commit}
                if path.endswith("/git/refs"):
                    branch = payload["ref"].removeprefix("refs/heads/")
                    self.branches[branch] = payload["sha"]
                    return {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
                raise AssertionError(f"Unexpected GitHub API request: {method} {path}")

        api = PublishingAPI()
        before = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
        }
        after = {**before, "chat.py": "def respond(): return 'updated'\n"}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            first = github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
            second = github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
            self.assertEqual(first, second)
            self.assertRegex(first["branch"], r"^agent/issue-123-[a-f0-9]{16}$")
            self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)
            self.assertEqual(sum(path.endswith("/git/commits") for _, path, _ in api.requests), 1)
            self.assertEqual(first["base_branch"], "main")
            self.assertEqual(first["base_branch_sha"], api.base)

            write_count = sum(method == "POST" for method, _, _ in api.requests)
            api.default_branch = "release"
            with self.assertRaisesRegex(CodingError, "default branch changed"):
                github_coding.publish_snapshot(
                    123, api.base, after,
                    approved_base_branch="main", approved_base_sha=api.base,
                )
            api.default_branch = "main"
            api.base_ref = "f" * 40
            with self.assertRaisesRegex(CodingError, "base branch revision changed"):
                github_coding.publish_snapshot(
                    123, api.base, after,
                    approved_base_branch="main", approved_base_sha=api.base,
                )
            self.assertEqual(sum(method == "POST" for method, _, _ in api.requests), write_count)

    def test_publish_refuses_to_reuse_a_deterministic_branch_with_tampered_contents(self):
        import hashlib

        class PublishingAPI:
            def __init__(self):
                self.base = "a" * 40
                self.default_branch = "main"
                self.base_ref = self.base
                self.base_tree = "b" * 40
                self.published_tree = "d" * 40
                self.published_commit = "e" * 40
                self.branches = {}
                self.blobs = {}
                self.trees = {}
                self.commits = {
                    self.base: {"sha": self.base, "tree": {"sha": self.base_tree}, "parents": []}
                }
                original = {
                    "app.py": "from chat import respond\n",
                    "chat.py": "def respond(): return 'base'\n",
                    "scripts/check.py": "pass\n",
                    ".env": "TOKEN=fixture-secret\n",
                }
                entries = []
                for path, content in original.items():
                    sha = hashlib.sha1(content.encode()).hexdigest()
                    self.blobs[sha] = content
                    entries.append({"path": path, "type": "blob", "mode": "100644",
                                    "sha": sha, "size": len(content.encode())})
                self.trees[self.base_tree] = entries

            def __enter__(self):
                return self

            def __exit__(self, *_):
                pass

            def repository(self):
                return {"default_branch": self.default_branch}

            def ref(self, branch):
                return self.base_ref if branch == "main" else self.branches.get(branch)

            def ref_optional(self, branch):
                return self.branches.get(branch)

            def commit(self, revision):
                return self.commits[revision]

            def tree(self, tree_sha):
                return list(self.trees[tree_sha])

            def blob(self, sha, size):
                return self.blobs[sha]

            def request(self, method, path, payload=None, **kwargs):
                if path.endswith("/git/blobs"):
                    import base64
                    content = base64.b64decode(payload["content"]).decode("utf-8")
                    sha = hashlib.sha1(content.encode()).hexdigest()
                    self.blobs[sha] = content
                    return {"sha": sha}
                if path.endswith("/git/trees"):
                    current = {entry["path"]: dict(entry)
                               for entry in self.trees[payload["base_tree"]]}
                    for entry in payload["tree"]:
                        current[entry["path"]] = {
                            **entry, "size": len(self.blobs[entry["sha"]].encode("utf-8"))
                        }
                    self.trees[self.published_tree] = list(current.values())
                    return {"sha": self.published_tree}
                if path.endswith("/git/commits"):
                    self.commits[self.published_commit] = {
                        "sha": self.published_commit,
                        "tree": {"sha": payload["tree"]},
                        "parents": [{"sha": payload["parents"][0]}],
                    }
                    return {"sha": self.published_commit}
                if path.endswith("/git/refs"):
                    branch = payload["ref"].removeprefix("refs/heads/")
                    self.branches[branch] = payload["sha"]
                    return {"ref": payload["ref"], "object": {"sha": payload["sha"]}}
                raise AssertionError(f"Unexpected GitHub API request: {method} {path}")

        api = PublishingAPI()
        before = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
        }
        after = {**before, "chat.py": "def respond(): return 'updated'\n"}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            first = github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
            branch_tree = api.trees[api.published_tree]
            chat_entry = next(entry for entry in branch_tree if entry["path"] == "chat.py")
            readme_entry = next(entry for entry in branch_tree if entry["path"] == ".env")
            original_readme_sha = readme_entry["sha"]

            # A deterministic branch must preserve non-allowlisted files.
            readme_entry["sha"] = "f" * 40
            with self.assertRaisesRegex(CodingError, "outside the approved source allowlist"):
                github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
            readme_entry["sha"] = original_readme_sha

            # It must also retain each approved source file's original mode.
            original_mode = chat_entry["mode"]
            chat_entry["mode"] = "100755"
            with self.assertRaisesRegex(CodingError, "source file mode"):
                github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
            chat_entry["mode"] = original_mode

            # Finally, the selected source blob itself must match exactly.
            api.blobs[chat_entry["sha"]] = "def respond(): return 'tampered'\n"
            with self.assertRaisesRegex(CodingError, "different snapshot contents"):
                github_coding.publish_snapshot(123, api.base, after, approved_base_branch="main", approved_base_sha=api.base)
        self.assertEqual(api.branches[first["branch"]], first["commit_sha"])

    def test_publish_rechecks_approved_identity_after_blob_tree_and_commit_preparation(self):
        cases = [
            (stage, drift)
            for stage in ("blob", "tree", "commit")
            for drift in ("rename", "advance")
        ]
        for stage, drift in cases:
            with self.subTest(stage=stage, drift=drift):
                api = PublicationRaceAPI()
                if drift == "rename":
                    api.on_prepare[stage] = lambda current: setattr(current, "default_branch", "release")
                else:
                    api.on_prepare[stage] = lambda current: setattr(current, "base_ref", "f" * 40)
                with self.assertRaisesRegex(CodingError, "changed during publication object preparation"):
                    self.publish_fixture(api)
                self.assertFalse(any(path.endswith("/git/refs") for _, path, _ in api.requests))
                self.assertEqual(api.branches, {})

    def test_publish_revalidates_base_during_deterministic_branch_reuse(self):
        original_remote_source = github_coding.remote_source
        after = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'updated'\n",
            "scripts/check.py": "pass\n",
        }
        for drift in ("rename", "advance"):
            with self.subTest(drift=drift):
                api = PublicationRaceAPI()
                first = self.publish_fixture(api)

                def drift_after_existing_snapshot_read(revision, *, api=None):
                    result = original_remote_source(revision, api=api)
                    if drift == "rename":
                        api.default_branch = "release"
                    else:
                        api.base_ref = "f" * 40
                    return result

                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api), \
                     patch("github_coding.remote_source", side_effect=drift_after_existing_snapshot_read):
                    with self.assertRaisesRegex(CodingError, "during deterministic publication reuse"):
                        github_coding.publish_snapshot(
                            123, api.base, after,
                            approved_base_branch="main", approved_base_sha=api.base,
                        )
                self.assertEqual(api.branches[first["branch"]], first["commit_sha"])
                self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)
                self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_publish_recovers_an_ambiguous_ref_creation_only_after_full_revalidation(self):
        api = PublicationRaceAPI()
        api.raise_after_ref_create = True
        result = self.publish_fixture(api)
        self.assertEqual(api.branches[result["branch"]], result["commit_sha"])
        self.assertEqual(result["base_branch"], "main")
        self.assertEqual(result["base_branch_sha"], api.base)
        self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)

    def test_publish_ambiguous_ref_recovery_rejects_base_drift_and_keeps_ref(self):
        api = PublicationRaceAPI()
        api.raise_after_ref_create = True
        api.on_ref_created = lambda current, branch, sha: setattr(current, "base_ref", "f" * 40)
        with self.assertRaisesRegex(CodingError, "changed during deterministic publication reuse"):
            self.publish_fixture(api)
        branch, created_sha = next(iter(api.branches.items()))
        self.assertEqual(created_sha, api.published_commit)
        self.assertEqual(api.branches[branch], created_sha)
        self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_publish_ambiguous_recovery_never_deletes_a_ref_moved_by_another_actor(self):
        api = PublicationRaceAPI()
        api.raise_after_ref_create = True
        api.on_ref_created = lambda current, branch, sha: current.branches.__setitem__(branch, "f" * 40)
        with self.assertRaises(CodingError):
            self.publish_fixture(api)
        branch = next(iter(api.branches))
        self.assertEqual(api.branches[branch], "f" * 40)
        self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_publish_detects_post_creation_base_drift_and_leaves_branch_untouched(self):
        for drift in ("rename", "advance"):
            with self.subTest(drift=drift):
                api = PublicationRaceAPI()

                def change_base(current, branch, sha):
                    if drift == "rename":
                        current.default_branch = "release"
                    else:
                        current.base_ref = "f" * 40

                api.on_ref_created = change_base
                with self.assertRaisesRegex(CodingError, "after the publication branch was created"):
                    self.publish_fixture(api)
                branch, created_sha = next(iter(api.branches.items()))
                self.assertEqual(created_sha, api.published_commit)
                self.assertEqual(api.branches[branch], created_sha)
                self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)
                self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_publish_detects_branch_movement_after_creation_without_deleting_replacement(self):
        api = PublicationRaceAPI()
        api.on_ref_created = lambda current, branch, sha: current.branches.__setitem__(branch, "f" * 40)
        with self.assertRaisesRegex(CodingError, "publication branch changed during final verification"):
            self.publish_fixture(api)
        branch = next(iter(api.branches))
        self.assertEqual(api.branches[branch], "f" * 40)
        self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_draft_pr_reuses_existing_pull_request_for_exact_branch_and_commit(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(publication)]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertEqual(result["number"], 27)
        self.assertEqual(result["url"], api.existing_prs[0]["html_url"])
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET", "GET"])

    def test_draft_pr_rejects_an_exact_matching_closed_pr_without_writing(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(publication, state="closed")]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "closed or merged"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_rejects_an_exact_matching_merged_pr_without_writing(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(
            publication, state="closed", merged=True, merged_at="2026-12-12T20:00:00Z",
        )]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "closed or merged"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_rejects_an_exact_matching_open_non_draft_pr_without_writing(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(publication, draft=False)]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "open but not a draft"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_fails_closed_on_missing_or_malformed_state_and_draft_metadata(self):
        cases = [
            ({"state": None}, None, "state metadata"),
            ({"draft": None}, None, "draft metadata"),
            ({"draft": "false"}, None, "draft metadata"),
            ({"state": []}, None, "state metadata"),
            ({}, "state", "state metadata"),
            ({}, "draft", "draft metadata"),
            ({"merged": "false"}, None, "merged metadata"),
        ]
        for changes, missing_key, message in cases:
            with self.subTest(changes=changes, missing_key=missing_key):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                item = self.matching_pr(publication, **changes)
                if missing_key:
                    item.pop(missing_key)
                api.existing_prs = [item]
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaisesRegex(CodingError, message):
                        github_coding.open_pull_request(123, publication)
                self.assertIsNone(api.pr_payload)
                self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_never_reuses_wrong_repository_head_commit_or_base(self):
        cases = [
            ("head_repository", {"head": {"ref": "agent/issue-123-deadbeef", "sha": "b" * 40,
                                           "repo": {"full_name": "other/repo"}}}, True),
            ("head_branch", {"head": {"ref": "agent/issue-123-other", "sha": "b" * 40,
                                      "repo": {"full_name": github_coding.REPOSITORY}}}, False),
            ("head_commit", {"head": {"ref": "agent/issue-123-deadbeef", "sha": "f" * 40,
                                      "repo": {"full_name": github_coding.REPOSITORY}}}, True),
            ("base_repository", {"base": {"ref": "main", "sha": "a" * 40,
                                           "repo": {"full_name": "other/repo"}}}, True),
            ("base_branch", {"base": {"ref": "release", "sha": "a" * 40,
                                       "repo": {"full_name": github_coding.REPOSITORY}}}, False),
            ("base_revision", {"base": {"ref": "main", "sha": "f" * 40,
                                         "repo": {"full_name": github_coding.REPOSITORY}}}, True),
        ]
        for label, change, conflicting_identity in cases:
            with self.subTest(label=label):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                api.existing_prs = [self.matching_pr(publication, **change)]
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    if conflicting_identity:
                        with self.assertRaisesRegex(CodingError, "does not match the approved publication"):
                            github_coding.open_pull_request(123, publication)
                        self.assertIsNone(api.pr_payload)
                        self.assertEqual([method for method, _, _ in api.requests], ["GET"])
                    else:
                        result = github_coding.open_pull_request(123, publication)
                        self.assertEqual(result["number"], 9)
                        self.assertIsNotNone(api.pr_payload)
                        self.assertEqual(api.pr_payload["draft"], True)

    def test_draft_pr_rejects_multiple_conflicting_exact_matches(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [
            self.matching_pr(publication, number=27),
            self.matching_pr(publication, number=28, draft=False),
        ]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "Multiple pull requests already use this publication branch"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_rejects_exact_and_stale_same_branch_base_conflict(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        stale = self.matching_pr(
            publication, number=28,
            head={"ref": publication["branch"], "sha": "f" * 40,
                  "repo": {"full_name": github_coding.REPOSITORY}},
        )
        api.existing_prs = [self.matching_pr(publication), stale]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "Multiple pull requests already use this publication branch"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

    def test_draft_pr_lookup_paginates_before_reusing_an_existing_draft(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        page_one = [self.matching_pr(
            publication, number=index + 1,
            head={"ref": "agent/issue-123-other", "sha": publication["commit_sha"],
                  "repo": {"full_name": github_coding.REPOSITORY}},
        ) for index in range(100)]
        api.existing_pr_pages = {1: page_one, 2: [self.matching_pr(publication, number=200)]}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication)
        self.assertEqual(result["number"], 200)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET", "GET", "GET"])

    def test_draft_pr_lookup_fails_closed_when_pagination_exceeds_safety_limit(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_pr_pages = {
            page: [self.matching_pr(
                publication, number=(page - 1) * 100 + index + 1,
                head={"ref": "agent/issue-123-other", "sha": publication["commit_sha"],
                      "repo": {"full_name": github_coding.REPOSITORY}},
            ) for index in range(100)]
            for page in range(1, 21)
        }
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "exceeded its safety limit"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"] * 20)

    def test_draft_pr_creation_response_must_confirm_open_draft_and_exact_identity(self):
        cases = [
            ({"state": "closed"}, "not confirmed open"),
            ({"state": None}, "state metadata"),
            ({"draft": False}, "not a draft"),
            ({"draft": None}, "draft metadata"),
            ({"head": {"ref": "agent/issue-123-deadbeef", "sha": "f" * 40,
                       "repo": {"full_name": github_coding.REPOSITORY}}}, "does not match the approved publication"),
            ({"base": {"ref": "main", "sha": "f" * 40,
                       "repo": {"full_name": github_coding.REPOSITORY}}}, "does not match the approved publication"),
            ({"head": {"ref": "agent/issue-123-deadbeef", "sha": "b" * 40,
                       "repo": {"full_name": "other/repo"}}}, "does not match the approved publication"),
        ]
        for changes, message in cases:
            with self.subTest(changes=changes):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                original_request = api.request

                def changed_response(method, path, payload=None, **kwargs):
                    result = original_request(method, path, payload, **kwargs)
                    if method == "POST":
                        result.update(changes)
                    return result

                api.request = changed_response
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaisesRegex(CodingError, message):
                        github_coding.open_pull_request(123, publication)
                self.assertIsNotNone(api.pr_payload)

    def test_draft_pr_recovers_lost_create_response_by_reusing_existing_open_draft(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.raise_after_pr_create = True
        api.on_pr_create = lambda current: setattr(
            current, "existing_prs", [self.matching_pr(publication, number=33)],
        )
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertEqual(result["number"], 33)
        self.assertEqual(result["state"], "open")
        self.assertIs(result["draft"], True)
        self.assertEqual(api.pr_payload["draft"], True)
        self.assertEqual([method for method, _, _ in api.requests].count("POST"), 1)
        self.assertEqual([method for method, _, _ in api.requests].count("GET"), 3)

    def test_draft_pr_post_creation_default_branch_drift_is_not_reported_as_success(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.on_pr_create = lambda current: setattr(current, "default_branch", "release")
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "after draft PR creation"):
                github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertIsNotNone(api.pr_payload)
        self.assertEqual(api.pr_payload["draft"], True)
        self.assertEqual([method for method, _, _ in api.requests], ["GET", "POST"])

    def test_draft_pr_uses_the_explicitly_approved_nondefault_named_base_branch(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        publication["base_branch"] = "release/stable"
        api = self.FakeAPI(base, commit, parent)
        api.default_branch = "release/stable"
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertEqual(result["number"], 9)
        self.assertEqual(api.pr_payload["base"], "release/stable")
        self.assertIn("base=release%2Fstable", api.requests[0][1])

    def test_draft_pr_rejects_repository_default_branch_rename(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.default_branch = "release"
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "default branch changed"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual(api.requests, [])

    def test_draft_pr_rejects_approved_base_branch_revision_advance(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.base_ref = "f" * 40
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "base branch revision changed"):
                github_coding.open_pull_request(123, publication)
        self.assertIsNone(api.pr_payload)
        self.assertEqual(api.requests, [])


    def test_existing_pr_reuse_revalidates_base_identity_after_lookup(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})

        class ChangingAPI(self.FakeAPI):
            def request(self, method, path, payload=None, **kwargs):
                result = super().request(method, path, payload, **kwargs)
                if method == "GET":
                    self.default_branch = "release"
                return result

        api = ChangingAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(publication, number=9)]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "default branch changed while checking an existing PR"):
                github_coding.open_pull_request(123, publication)
        self.assertFalse(any(method == "POST" for method, _, _ in api.requests))

    def test_draft_pr_rechecks_base_branch_name_immediately_before_creation(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})

        class ChangingAPI(self.FakeAPI):
            def issue(self, number):
                self.default_branch = "release"
                return super().issue(number)

        api = ChangingAPI(base, commit, parent)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "default branch changed before draft PR creation"):
                github_coding.open_pull_request(123, publication)
        self.assertFalse(any(method == "POST" for method, _, _ in api.requests))

    def test_draft_pr_rechecks_base_revision_immediately_before_creation(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})

        class ChangingAPI(self.FakeAPI):
            def issue(self, number):
                self.base_ref = "f" * 40
                return super().issue(number)

        api = ChangingAPI(base, commit, parent)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "base branch revision changed before draft PR creation"):
                github_coding.open_pull_request(123, publication)
        self.assertFalse(any(method == "POST" for method, _, _ in api.requests))

    def test_draft_pr_rejects_existing_same_branch_entry_with_different_commit(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        api.existing_prs = [self.matching_pr(
            publication, head={"ref": publication["branch"], "sha": "f" * 40,
                               "repo": {"full_name": github_coding.REPOSITORY}},
        )]
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "does not match the approved publication"):
                github_coding.open_pull_request(123, publication, "Approved summary")
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET"])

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


    def test_publish_detects_ref_movement_during_final_base_revalidation(self):
        api = PublicationRaceAPI()
        def move_ref_during_final_base_read(current, calls):
            if calls == 4:
                branch = next(iter(current.branches))
                current.branches[branch] = "f" * 40
        api.on_repository = move_ref_during_final_base_read
        with self.assertRaisesRegex(CodingError, "publication branch changed during final verification"):
            self.publish_fixture(api)
        branch = next(iter(api.branches))
        self.assertEqual(api.branches[branch], "f" * 40)
        self.assertNotEqual(api.branches[branch], api.published_commit)
        self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)
        self.assertFalse(any(method == "DELETE" for method, _, _ in api.requests))

    def test_reuse_detects_ref_movement_during_final_base_revalidation(self):
        api = PublicationRaceAPI()
        first = self.publish_fixture(api)
        branch = first["branch"]
        observed = []
        api.reuse_snapshot_reconstructed = False
        api.final_base_ref_observed = False
        original_remote_source = github_coding.remote_source

        def reconstruct_reuse_source_snapshot(revision=None, *, api=None):
            result = original_remote_source(revision, api=api)
            if api is race_api and revision == first["commit_sha"]:
                race_api.reuse_snapshot_reconstructed = True
                observed.append(("reuse_source_snapshot_reconstructed", revision))
            return result

        race_api = api

        def move_publication_ref_during_final_approved_base_read(current, branch_name, approved_sha):
            if branch_name == "main" and current.reuse_snapshot_reconstructed:
                self.assertEqual(approved_sha, current.base)
                current.final_base_ref_observed = True
                observed.append(("final_approved_base_ref_read", branch_name, approved_sha))
                current.branches[branch] = "f" * 40

        def observe_final_publication_ref(current, branch_name, observed_sha):
            if branch_name == branch:
                if current.final_base_ref_observed:
                    observed.append(("final_publication_ref_read", branch_name, observed_sha))
                elif not current.reuse_snapshot_reconstructed:
                    observed.append(("publication_ref_probe", branch_name, observed_sha))
                else:
                    observed.append(("publication_ref_read_before_final_base", branch_name, observed_sha))

        api.on_ref = move_publication_ref_during_final_approved_base_read
        api.on_ref_optional = observe_final_publication_ref
        after = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'updated'\n",
            "scripts/check.py": "pass\n",
        }
        initial_write_count = len(api.requests)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api), \
             patch("github_coding.remote_source", side_effect=reconstruct_reuse_source_snapshot):
            with self.assertRaisesRegex(CodingError, "deterministic publication branch changed during verification"):
                github_coding.publish_snapshot(
                    123, api.base, after,
                    approved_base_branch="main", approved_base_sha=api.base,
                )

        event_names = [event[0] for event in observed]
        self.assertEqual(event_names, [
            "publication_ref_probe",
            "reuse_source_snapshot_reconstructed",
            "final_approved_base_ref_read",
            "final_publication_ref_read",
        ])
        self.assertTrue(api.final_base_ref_observed)
        self.assertEqual(observed[0], ("publication_ref_probe", branch, first["commit_sha"]))
        self.assertEqual(observed[2], ("final_approved_base_ref_read", "main", api.base))
        self.assertEqual(observed[3], ("final_publication_ref_read", branch, "f" * 40))
        self.assertEqual(api.branches[branch], "f" * 40)
        self.assertNotEqual(api.branches[branch], first["commit_sha"])
        new_requests = api.requests[initial_write_count:]
        self.assertFalse(any(method in {"POST", "DELETE"} for method, _, _ in new_requests))
        self.assertEqual(sum(path.endswith("/git/refs") for _, path, _ in api.requests), 1)

    def test_existing_pr_final_get_detects_closed_state_transition(self):
        publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
        api = self.FakeAPI(base, commit, parent)
        existing = self.matching_pr(publication, number=27)
        api.existing_prs = [existing]
        reads = {"head": 0}
        def close_during_final_identity_read(current, branch):
            if branch == publication["branch"]:
                reads["head"] += 1
                if reads["head"] == 2:
                    existing.update({"state": "closed"})
        api.on_ref = close_during_final_identity_read
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "closed or merged"):
                github_coding.open_pull_request(123, publication)
        self.assertEqual(reads["head"], 2)
        self.assertIn(("GET", f"/repos/{github_coding.REPOSITORY}/pulls/27", None), api.requests)
        self.assertFalse(any(method == "POST" for method, _, _ in api.requests))

    def test_created_pr_final_get_detects_non_draft_and_merged_transitions(self):
        cases = [
            ("ready", {"draft": False}, "not a draft"),
            ("merged", {"state": "closed", "merged": True,
                        "merged_at": "2026-12-12T20:00:00Z"}, "not confirmed open"),
        ]
        for label, changes, expected_error in cases:
            with self.subTest(label=label):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                reads = {"head": 0}
                def change_during_final_identity_read(current, branch):
                    if branch == publication["branch"]:
                        reads["head"] += 1
                        if reads["head"] == 3:
                            current.existing_prs[-1].update(changes)
                api.on_ref = change_during_final_identity_read
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaisesRegex(CodingError, expected_error):
                        github_coding.open_pull_request(123, publication, "Approved summary")
                self.assertEqual(reads["head"], 3)
                self.assertEqual(sum(method == "POST" for method, _, _ in api.requests), 1)
                self.assertIn(("GET", f"/repos/{github_coding.REPOSITORY}/pulls/9", None), api.requests)


    def test_final_individual_pr_get_rejects_identity_and_metadata_tampering_across_all_paths(self):
        cases = [
            ("number", lambda item: item.update({"number": 28}), "final pull-request identity"),
            ("head repository", lambda item: item["head"].update({"repo": {"full_name": "other/repo"}}), "final pull-request identity"),
            ("base repository", lambda item: item["base"].update({"repo": {"full_name": "other/repo"}}), "final pull-request identity"),
            ("head branch", lambda item: item["head"].update({"ref": "agent/issue-123-other"}), "final pull-request identity"),
            ("base branch", lambda item: item["base"].update({"ref": "release"}), "final pull-request identity"),
            ("head SHA", lambda item: item["head"].update({"sha": "f" * 40}), "final pull-request identity"),
            ("base SHA", lambda item: item["base"].update({"sha": "f" * 40}), "final pull-request identity"),
            ("missing head object", lambda item: item.update({"head": None}), "final pull-request identity"),
            ("missing base object", lambda item: item.update({"base": None}), "final pull-request identity"),
            ("invalid state", lambda item: item.update({"state": "pending"}), "state metadata"),
            ("invalid draft type", lambda item: item.update({"draft": "false"}), "draft metadata"),
            ("missing draft", lambda item: item.pop("draft"), "draft metadata"),
            ("missing merged", lambda item: item.pop("merged"), "merged metadata"),
            ("invalid merged type", lambda item: item.update({"merged": "false"}), "merged metadata"),
            ("missing merged_at", lambda item: item.pop("merged_at"), "merged-at metadata"),
            ("invalid merged_at type", lambda item: item.update({"merged_at": 123}), "merged-at metadata"),
            ("merged flag true while open", lambda item: item.update({"merged": True}), "closed or merged"),
            ("merged_at set while merged false", lambda item: item.update({"merged_at": "2026-12-12T20:00:00Z"}), "closed or merged"),
            ("invalid PR URL", lambda item: item.update({"html_url": "https://example.invalid/pull/27"}), "number or URL metadata"),
        ]
        flows = ("existing-reuse", "new-create", "ambiguous-create-recovery")
        for flow in flows:
            for label, mutate, expected_error in cases:
                with self.subTest(flow=flow, case=label):
                    publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                    api = self.FakeAPI(base, commit, parent)
                    if flow == "existing-reuse":
                        pr_number = 27
                        api.existing_prs = [self.matching_pr(publication, number=pr_number)]
                        expected_posts = 0
                    elif flow == "new-create":
                        pr_number = 9
                        expected_posts = 1
                    else:
                        pr_number = 33
                        expected_posts = 1
                        api.raise_after_pr_create = True
                        api.on_pr_create = lambda current, pub=publication: setattr(
                            current, "existing_prs", [self.matching_pr(pub, number=33)],
                        )
                    api.on_pr_get = lambda current, item, change=mutate: change(item)
                    final_get_path = f"/repos/{github_coding.REPOSITORY}/pulls/{pr_number}"
                    effective_error = expected_error
                    if label in {"merged flag true while open", "merged_at set while merged false"}:
                        effective_error = (
                            "not confirmed open" if flow == "new-create" else "closed or merged"
                        )
                    with patch("github_coding._saved_token", return_value="fixture-token"), \
                         patch("github_coding.GitHubAPI", return_value=api):
                        with self.assertRaisesRegex(CodingError, effective_error):
                            github_coding.open_pull_request(123, publication, "Approved summary")
                    self.assertIn(("GET", final_get_path, None), api.requests)
                    self.assertEqual(
                        sum(method == "GET" and path == final_get_path for method, path, _ in api.requests),
                        1,
                    )
                    self.assertEqual(
                        sum(method == "POST" for method, _, _ in api.requests),
                        expected_posts,
                    )
                    if flow == "existing-reuse":
                        self.assertIsNone(api.pr_payload)
                    else:
                        self.assertEqual(api.pr_payload["draft"], True)

if __name__ == "__main__":
    unittest.main()

"""Offline tests for the trusted GitHub coding broker."""
import base64
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import unittest
from urllib.parse import unquote
from unittest.mock import MagicMock, patch
import httpx
import github_coding
from terminal_runner import CodingError


def _git_blob_sha(raw, algorithm="sha1"):
    return hashlib.new(algorithm, f"blob {len(raw)}\0".encode("ascii") + raw).hexdigest()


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
            sha = _git_blob_sha(content.encode())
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

    def blob(self, sha, size, *, path=None):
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
            sha = _git_blob_sha(content.encode())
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

    def test_client_does_not_follow_redirects(self):
        def handler(request):
            return httpx.Response(302, headers={"Location": "https://evil.example/steal"})
        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaises(CodingError):
                api.request("GET", "/repos/Yang-128/my-ai-agent")

    def test_response_chunk_helper_checks_limit_before_copying_and_bounds_each_extend(self):
        class TrackingBuffer:
            def __init__(self):
                self.data = bytearray()
                self.extend_sizes = []

            def __len__(self):
                return len(self.data)

            def extend(self, value):
                self.extend_sizes.append(len(value))
                self.data.extend(value)

        rejected = TrackingBuffer()
        with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
            github_coding._append_bounded_chunk(rejected, b"x" * 1025, 1024)
        self.assertEqual(rejected.extend_sizes, [])
        self.assertEqual(len(rejected), 0)

        accepted = TrackingBuffer()
        payload = b"y" * 200_000
        github_coding._append_bounded_chunk(accepted, payload, len(payload))
        self.assertEqual(bytes(accepted.data), payload)
        self.assertTrue(accepted.extend_sizes)
        self.assertLessEqual(max(accepted.extend_sizes), github_coding.MAX_RESPONSE_CHUNK_BYTES)

    def test_response_accumulator_rejects_cumulative_chunk_overflow_before_second_copy(self):
        class TrackingBuffer:
            def __init__(self):
                self.data = bytearray()
                self.extend_sizes = []

            def __len__(self):
                return len(self.data)

            def extend(self, value):
                self.extend_sizes.append(len(value))
                self.data.extend(value)

        buffer = TrackingBuffer()
        github_coding._append_bounded_chunk(buffer, b"a" * 700, 1024)
        with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
            github_coding._append_bounded_chunk(buffer, b"b" * 325, 1024)
        self.assertEqual(len(buffer), 700)
        self.assertEqual(buffer.extend_sizes, [700])
        self.assertEqual(bytes(buffer.data), b"a" * 700)

    def test_request_rejects_cumulative_stream_overflow_before_copying_second_chunk(self):
        class TwoChunks(httpx.SyncByteStream):
            def __iter__(self):
                yield b" " * 700
                yield b" " * 325

            def close(self):
                pass

        def handler(request):
            return httpx.Response(200, stream=TwoChunks())

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)

    def test_default_httpx_transport_currently_delivers_bounded_http11_read_chunks(self):
        # This records the current default HTTPX/httpcore HTTP/1.1 behavior. It
        # is deliberately not treated as a configurable/public guarantee: the
        # application still rejects oversized chunks from custom transports.
        payload = b'{"data":"' + b"x" * 200_000 + b'"}'

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                for offset in range(0, len(payload), 128 * 1024):
                    self.wfile.write(payload[offset:offset + 128 * 1024])
                    self.wfile.flush()

            def log_message(self, *_):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        observed_chunks = []
        append = github_coding._append_bounded_chunk

        def record_chunk(buffer, chunk, limit):
            observed_chunks.append(memoryview(chunk).nbytes)
            append(buffer, chunk, limit)

        try:
            with patch.object(github_coding, "API_BASE", f"http://127.0.0.1:{server.server_port}"), \
                    patch.object(github_coding, "_append_bounded_chunk", side_effect=record_chunk):
                with github_coding.GitHubAPI("x" * 40) as api:
                    result = api.request("GET", "/repos/Yang-128/my-ai-agent", limit=len(payload))
            self.assertEqual(len(result["data"]), 200_000)
            self.assertTrue(observed_chunks)
            self.assertLessEqual(max(observed_chunks), github_coding.MAX_RESPONSE_CHUNK_BYTES)
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_request_rejects_oversized_unknown_length_chunk_before_buffering(self):
        class OneLargeChunk(httpx.SyncByteStream):
            def __iter__(self):
                yield b"x" * 2048

            def close(self):
                pass

        def handler(request):
            return httpx.Response(200, stream=OneLargeChunk())

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)

    def test_request_rejects_content_length_before_consuming_response_stream(self):
        class UnreadableStream(httpx.SyncByteStream):
            consumed = False

            def __iter__(self):
                self.consumed = True
                yield b"x"

            def close(self):
                pass

        stream = UnreadableStream()

        def handler(request):
            return httpx.Response(200, headers={"Content-Length": "1025"}, stream=stream)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)
        self.assertFalse(stream.consumed)

    def test_request_rejects_compressed_response_without_decompressing_it(self):
        import gzip

        class UnreadableStream(httpx.SyncByteStream):
            consumed = False

            def __iter__(self):
                self.consumed = True
                yield gzip.compress(b"x" * 2_000_000)

            def close(self):
                pass

        stream = UnreadableStream()
        observed_headers = {}

        def handler(request):
            observed_headers.update(request.headers)
            return httpx.Response(
                200, headers={"Content-Encoding": "gzip"}, stream=stream,
            )

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "unsupported content encoding"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)
        self.assertEqual(observed_headers.get("accept-encoding"), "identity")
        self.assertFalse(stream.consumed)

    def test_request_rejects_invalid_content_length_metadata(self):
        def handler(request):
            return httpx.Response(
                200, headers={"Content-Length": "12, 12"}, content=b"{}",
            )

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "invalid response length"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)

    def test_request_handles_extremely_long_content_length_without_integer_conversion(self):
        def handler(request):
            return httpx.Response(
                200, headers={"Content-Length": "9" * 5000}, content=b"{}",
            )

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "response exceeded the size limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)

    def test_request_rejects_body_shorter_than_declared_content_length(self):
        def handler(request):
            return httpx.Response(
                200, headers={"Content-Length": "100"}, content=b"{}",
            )

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "incomplete response"):
                api.request("GET", "/repos/Yang-128/my-ai-agent", limit=1024)

    def test_request_rejects_excessive_json_nesting_before_parsing(self):
        depth = github_coding.MAX_JSON_NESTING + 1
        payload = b"[" * depth + b"0" + b"]" * depth

        def handler(request):
            return httpx.Response(200, content=payload)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "JSON nesting exceeded the limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent")

    def test_request_rejects_excessive_json_structure_before_object_construction(self):
        count = github_coding.MAX_JSON_STRUCTURE_UNITS + 1
        payload = b"[" + b",".join([b"0"] * count) + b"]"

        def handler(request):
            return httpx.Response(200, content=payload)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "JSON structure exceeded the limit"):
                api.request("GET", "/repos/Yang-128/my-ai-agent")

    def test_json_structure_budget_accepts_full_allowed_tree_entry_count(self):
        entries = [{
            "path": f"src/module_{index}.py",
            "mode": "100644",
            "type": "blob",
            "sha": "a" * 40,
            "size": 123,
            "url": "https://api.github.com/repos/example/repo/git/blobs/" + "a" * 40,
        } for index in range(github_coding.MAX_TREE_ENTRIES)]
        payload = bytearray(json.dumps({"truncated": False, "tree": entries}).encode("utf-8"))
        self.assertLess(len(payload), github_coding.MAX_GITHUB_RESPONSE_BYTES)
        github_coding._validate_json_structure(payload)

    def test_json_structure_budget_ignores_delimiters_inside_strings(self):
        payload = bytearray(json.dumps({"text": "[]{}:,\\\"" * 10_000}).encode("utf-8"))
        github_coding._validate_json_structure(payload)

    def test_request_translates_json_parser_recursion_error(self):
        depth = 11_000
        payload = b"[" * depth + b"0" + b"]" * depth

        def handler(request):
            return httpx.Response(200, content=payload)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api, \
                patch.object(github_coding, "_validate_json_structure"):
            with self.assertRaisesRegex(CodingError, "JSON structure is too deeply nested"):
                api.request("GET", "/repos/Yang-128/my-ai-agent")

    @staticmethod
    def git_blob_sha(raw, algorithm="sha1"):
        return _git_blob_sha(raw, algorithm)

    def call_blob(self, payload, expected_sha, expected_size, path="app.py"):
        def handler(request):
            self.assertTrue(request.url.path.endswith("/git/blobs/" + expected_sha))
            return httpx.Response(200, json=payload)

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            return api.blob(expected_sha, expected_size, path=path)

    def blob_payload(self, raw, *, content=None, sha=None, size=None, encoding="base64", extra=None):
        expected_sha = self.git_blob_sha(raw)
        payload = {
            "encoding": encoding,
            "content": base64.b64encode(raw).decode("ascii") if content is None else content,
            "sha": expected_sha if sha is None else sha,
            "size": len(raw) if size is None else size,
        }
        if extra:
            payload.update(extra)
        return payload, expected_sha

    def remote_source_transport(self, contents, *, corrupt_path=None):
        revision, tree_sha = "a" * 40, "b" * 40
        records = {}
        entries = []
        for path, text in contents.items():
            raw = text.encode("utf-8")
            sha = self.git_blob_sha(raw)
            records[sha] = {"encoding": "base64", "content": base64.b64encode(raw).decode("ascii"),
                            "sha": sha, "size": len(raw)}
            entries.append({"path": path, "mode": "100644", "type": "blob", "sha": sha, "size": len(raw)})
        if corrupt_path is not None:
            target = next(entry for entry in entries if entry["path"] == corrupt_path)
            original = records[target["sha"]]["content"]
            replacement = ("A" if original[:1] != "A" else "B") + original[1:]
            records[target["sha"]]["content"] = replacement

        blob_paths = []

        def handler(request):
            path = request.url.path
            if path.endswith("/repos/" + github_coding.REPOSITORY):
                return httpx.Response(200, json={"full_name": github_coding.REPOSITORY, "default_branch": "main"})
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": revision}})
            if path.endswith("/git/commits/" + revision):
                return httpx.Response(200, json={"sha": revision, "tree": {"sha": tree_sha}})
            if path.endswith("/git/trees/" + tree_sha):
                return httpx.Response(200, json={"truncated": False, "tree": entries})
            if "/git/blobs/" in path:
                blob_paths.append(next((entry["path"] for entry in entries if path.endswith(entry["sha"])), "<unknown>"))
                sha = path.rsplit("/", 1)[-1]
                if sha in records:
                    return httpx.Response(200, json=records[sha])
            return httpx.Response(404, json={"message": "not found"})

        return httpx.MockTransport(handler), blob_paths

    def test_blob_accepts_ordinary_valid_base64(self):
        raw = b"print('ok')\n"
        payload, sha = self.blob_payload(raw)
        self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode())

    def test_blob_accepts_canonical_base64_for_one_two_and_three_byte_payloads(self):
        for raw in (b"a", b"ab", b"abc"):
            with self.subTest(raw=raw):
                payload, sha = self.blob_payload(raw)
                encoded = payload["content"]
                self.assertEqual(base64.b64decode(encoded, validate=True), raw)
                self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode("ascii"))

    def test_blob_accepts_legitimate_base64_line_wrapping(self):
        raw = (b"line-wrapped source content " * 12)
        payload, sha = self.blob_payload(raw)
        encoded = payload["content"]
        payload["content"] = "\n".join(encoded[index:index + 76] for index in range(0, len(encoded), 76))
        self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode())

    def test_blob_accepts_only_permitted_ascii_whitespace_variations(self):
        raw = b"permitted whitespace in base64 content"
        payload, sha = self.blob_payload(raw)
        encoded = payload["content"]
        payload["content"] = " \t" + encoded[:8] + "\r\n" + encoded[8:20] + "\t " + encoded[20:] + "\r"
        self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode())

    def test_blob_rejects_invalid_base64_characters(self):
        raw = b"invalid base64"
        payload, sha = self.blob_payload(raw)
        payload["content"] = payload["content"][:4] + "!" + payload["content"][5:]
        with self.assertRaisesRegex(CodingError, r"app\.py.*malformed Base64"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_ascii_whitespace_outside_the_explicit_allowlist(self):
        raw = b"vertical tab is not permitted whitespace"
        payload, sha = self.blob_payload(raw)
        encoded = payload["content"]
        payload["content"] = encoded[:4] + "\v" + encoded[4:]
        with self.assertRaisesRegex(CodingError, r"app\.py.*malformed Base64"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_response_size_limit_is_applied_before_json_or_base64_decoding(self):
        expected_sha = "a" * 40
        def handler(request):
            return httpx.Response(200, content=b"x" * (github_coding.MAX_FILE_BYTES * 2 + 1))

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            with self.assertRaisesRegex(CodingError, r"app\.py.*invalid size.*maximum response size"):
                api.blob(expected_sha, 1, path="app.py")

    def test_blob_reports_invalid_json_as_an_incomplete_response(self):
        expected_sha = "a" * 40

        def handler(request):
            return httpx.Response(200, content=b'{"encoding":"base64","content":"YWJj"')

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            with self.assertRaisesRegex(CodingError, r"app\.py.*incomplete response"):
                api.blob(expected_sha, 3, path="app.py")

    def test_blob_reports_transport_protocol_truncation_with_file_context(self):
        expected_sha = "a" * 40

        def handler(request):
            raise httpx.RemoteProtocolError("fixture connection closed mid-response")

        with github_coding.GitHubAPI(
            "x" * 40, transport=httpx.MockTransport(handler),
        ) as api:
            with self.assertRaisesRegex(CodingError, r"app\.py.*incomplete response"):
                api.blob(expected_sha, 3, path="app.py")

    def test_blob_request_failures_keep_safe_file_context_and_categories(self):
        expected_sha = "a" * 40
        cases = [
            (401, {}, "GitHub authentication failure"),
            (403, {}, "GitHub permission failure"),
            (403, {"X-RateLimit-Remaining": "0"}, "GitHub API rate limit"),
            (403, {"Retry-After": "30"}, "GitHub API rate limit"),
            (429, {}, "GitHub API rate limit"),
            (503, {}, "GitHub request failed (HTTP 503)"),
        ]
        for status, headers, category in cases:
            with self.subTest(status=status, headers=headers):
                def handler(request):
                    return httpx.Response(status, headers=headers, content=b"sensitive body must not be surfaced")

                with github_coding.GitHubAPI(
                    "x" * 40, transport=httpx.MockTransport(handler),
                ) as api:
                    with self.assertRaises(CodingError) as raised:
                        api.blob(expected_sha, 3, path="docs/EXAMPLE.md")
                message = str(raised.exception)
                self.assertIn("docs/EXAMPLE.md", message)
                self.assertIn(expected_sha[:12] + "…", message)
                self.assertIn(category, message)
                self.assertNotIn("sensitive body", message)

    def test_blob_rejects_missing_content(self):
        raw = b"missing content"
        payload, sha = self.blob_payload(raw)
        payload.pop("content")
        with self.assertRaisesRegex(CodingError, r"app\.py.*missing content"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_non_string_content(self):
        raw = b"wrong content type"
        payload, sha = self.blob_payload(raw)
        payload["content"] = {"base64": payload["content"]}
        with self.assertRaisesRegex(CodingError, r"app\.py.*non-string content"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_unsupported_encoding(self):
        raw = b"unsupported encoding"
        payload, sha = self.blob_payload(raw, encoding="utf-8")
        with self.assertRaisesRegex(CodingError, r"app\.py.*unsupported encoding"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_incomplete_or_truncated_content(self):
        raw = b"truncated content must fail"
        payload, sha = self.blob_payload(raw)
        payload["content"] = payload["content"][:-4]
        with self.assertRaisesRegex(CodingError, r"app\.py.*incomplete response"):
            self.call_blob(payload, sha, len(raw))

        payload, sha = self.blob_payload(raw, extra={"truncated": True})
        with self.assertRaisesRegex(CodingError, r"app\.py.*incomplete response"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_reported_size_smaller_than_decoded_content(self):
        raw = b"reported size too small"
        payload, sha = self.blob_payload(raw, size=len(raw) - 1)
        with self.assertRaisesRegex(CodingError, r"app\.py.*invalid size"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_reported_size_larger_than_decoded_content(self):
        raw = b"reported size too large"
        payload, sha = self.blob_payload(raw, size=len(raw) + 1)
        with self.assertRaisesRegex(CodingError, r"app\.py.*invalid size"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_incorrect_expected_git_blob_sha(self):
        raw = b"correct bytes but wrong tree SHA"
        actual_sha = self.git_blob_sha(raw)
        wrong_sha = self.git_blob_sha(b"different bytes")
        payload, _ = self.blob_payload(raw, sha=wrong_sha)
        with self.assertRaisesRegex(CodingError, r"app\.py.*SHA mismatch"):
            self.call_blob(payload, wrong_sha, len(raw))
        self.assertNotEqual(actual_sha, wrong_sha)

    def test_blob_rejects_valid_sha_metadata_with_corrupted_content(self):
        raw = b"abc"
        payload, sha = self.blob_payload(raw, content="YWFj")  # decodes to b"aac"
        with self.assertRaisesRegex(CodingError, r"app\.py.*SHA mismatch"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_accepts_empty_file(self):
        raw = b""
        payload, sha = self.blob_payload(raw)
        self.assertEqual(self.call_blob(payload, sha, 0), "")

    def test_blob_rejects_noncanonical_base64_pad_bits(self):
        raw = b"a"
        payload, sha = self.blob_payload(raw, content="YR==")
        # YR== decodes to the same byte with permissive decoders, but its unused
        # pad bits are non-zero and the canonical representation is YQ==.
        with self.assertRaisesRegex(CodingError, "non-canonical encoding"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_missing_extra_and_misplaced_base64_padding(self):
        raw = b"a"
        for content in ("YQ=", "YQ===", "Y=Q="):
            with self.subTest(content=content):
                payload, sha = self.blob_payload(raw, content=content)
                with self.assertRaises(CodingError):
                    self.call_blob(payload, sha, len(raw))

    def test_blob_accepts_exact_individual_file_size_limit(self):
        raw = b"x" * github_coding.MAX_FILE_BYTES
        payload, sha = self.blob_payload(raw)
        self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode("ascii"))

    def test_blob_rejects_individual_file_size_one_byte_over_limit_before_request(self):
        expected_sha = "a" * 40
        called = False

        def handler(request):
            nonlocal called
            called = True
            return httpx.Response(200, json={})

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaisesRegex(CodingError, "invalid size in the pinned Git tree"):
                api.blob(expected_sha, github_coding.MAX_FILE_BYTES + 1, path="app.py")
        self.assertFalse(called)

    def test_blob_supports_sha256_git_object_format(self):
        raw = b"sha256 repositories use the 64-character object ID"
        sha = self.git_blob_sha(raw, "sha256")
        payload = {"encoding": "base64", "content": base64.b64encode(raw).decode("ascii"),
                   "sha": sha, "size": len(raw)}
        self.assertEqual(len(sha), 64)
        self.assertEqual(self.call_blob(payload, sha, len(raw)), raw.decode())

    def test_blob_rejects_missing_or_malformed_size_metadata(self):
        raw = b"invalid size metadata"
        payload, sha = self.blob_payload(raw)
        payload.pop("size")
        with self.assertRaisesRegex(CodingError, r"app\.py.*invalid size"):
            self.call_blob(payload, sha, len(raw))

        payload, sha = self.blob_payload(raw, size=True)
        with self.assertRaisesRegex(CodingError, r"app\.py.*invalid size"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_rejects_mismatched_response_sha(self):
        raw = b"response SHA was substituted"
        payload, sha = self.blob_payload(raw, sha="0" * 40)
        with self.assertRaisesRegex(CodingError, r"app\.py.*SHA mismatch"):
            self.call_blob(payload, sha, len(raw))

    def test_blob_diagnostics_include_safe_path_and_truncated_expected_sha(self):
        raw = b"safe diagnostic"
        payload, sha = self.blob_payload(raw)
        payload["content"] = payload["content"][:-4]
        with self.assertRaises(CodingError) as raised:
            self.call_blob(payload, sha, len(raw), path="docs/SECURITY.md")
        message = str(raised.exception)
        self.assertIn("docs/SECURITY.md", message)
        self.assertIn(sha[:12] + "…", message)
        self.assertNotIn(payload["content"], message)
        self.assertNotIn("x" * 40, message)

    def test_remote_source_pins_commit_and_filters_unsafe_paths(self):
        contents = {
            "app.py": "print('ok')\n",
            "chat.py": "def answer(): return True\n",
            "scripts/check.py": "pass\n",
            ".env": "TOKEN=fixture-secret\n",
        }
        transport, _ = self.remote_source_transport(contents)
        with github_coding.GitHubAPI("x" * 40, transport=transport) as api:
            revision, files = github_coding.remote_source(api=api)
        self.assertEqual(revision, "a" * 40)
        self.assertEqual(set(files), {"app.py", "chat.py", "scripts/check.py"})
        self.assertNotIn(".env", files)
        for path in ("app.py", "chat.py", "scripts/check.py"):
            self.assertEqual(files[path], contents[path])

    def test_remote_source_accepts_exact_aggregate_source_size_limit(self):
        maximum = github_coding.MAX_FILE_BYTES
        contents = {
            "app.py": "a" * maximum,
            "chat.py": "b" * maximum,
            "scripts/check.py": "c" * maximum,
        }
        for index in range(12):
            contents[f"module_{index:02d}.py"] = chr(100 + index) * maximum
        contents["last_module.py"] = "z" * (github_coding.MAX_SOURCE_BYTES - 15 * maximum)
        self.assertEqual(sum(len(value.encode("utf-8")) for value in contents.values()),
                         github_coding.MAX_SOURCE_BYTES)
        transport, _ = self.remote_source_transport(contents)
        with github_coding.GitHubAPI("x" * 40, transport=transport) as api:
            revision, files = github_coding.remote_source(api=api)
        self.assertEqual(revision, "a" * 40)
        self.assertEqual(set(files), set(contents))
        self.assertEqual(sum(len(value.encode("utf-8")) for value in files.values()),
                         github_coding.MAX_SOURCE_BYTES)

    def test_remote_source_rejects_aggregate_size_one_byte_over_limit(self):
        maximum = github_coding.MAX_FILE_BYTES
        contents = {
            "app.py": "a" * maximum,
            "chat.py": "b" * maximum,
            "scripts/check.py": "c" * maximum,
        }
        for index in range(12):
            contents[f"module_{index:02d}.py"] = chr(100 + index) * maximum
        contents["last_module.py"] = "z" * (github_coding.MAX_SOURCE_BYTES - 15 * maximum + 1)
        self.assertEqual(sum(len(value.encode("utf-8")) for value in contents.values()),
                         github_coding.MAX_SOURCE_BYTES + 1)
        transport, blob_paths = self.remote_source_transport(contents)
        with github_coding.GitHubAPI("x" * 40, transport=transport) as api:
            with self.assertRaisesRegex(CodingError, "exceeds the coding workspace size limit"):
                github_coding.remote_source(api=api)
        self.assertNotIn("last_module.py", blob_paths)
        self.assertEqual(len(blob_paths), 15)

    def test_git_tree_entry_schema_rejects_malformed_fields_and_modes(self):
        valid = {"path": "app.py", "type": "blob", "mode": "100644", "sha": "a" * 40, "size": 3}
        malformed = []
        for field, value in (
            ("path", None), ("path", []), ("path", ""), ("path", "/app.py"),
            ("path", "../app.py"), ("path", "src//app.py"), ("type", []),
            ("mode", []), ("mode", {}), ("mode", "040000"), ("sha", []),
            ("sha", "g" * 40), ("sha", "a" * 41), ("size", True), ("size", None),
        ):
            entry = dict(valid)
            entry[field] = value
            malformed.append((field, value, entry))
        missing_size = dict(valid)
        missing_size.pop("size")
        malformed.append(("size", "missing", missing_size))

        for field, value, entry in malformed:
            with self.subTest(field=field, value_type=type(value).__name__):
                requests = self._assert_json_endpoint_rejects(
                    {"truncated": False, "tree": [entry]}, lambda api: api.tree("b" * 40),
                    "GitHub source tree contains an invalid entry.",
                )
                self.assertEqual(len(requests), 1)

    def test_git_tree_keeps_valid_directories_submodules_and_symlink_entries(self):
        entries = [
            {"path": "src", "type": "tree", "mode": "040000", "sha": "a" * 40},
            {"path": "vendor/dependency", "type": "commit", "mode": "160000", "sha": "b" * 40},
            {"path": "link", "type": "blob", "mode": "120000", "sha": "c" * 40, "size": 9},
        ]

        def handler(request):
            return httpx.Response(200, json={"truncated": False, "tree": entries})

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            self.assertEqual(api.tree("d" * 40), entries)

    def test_tree_consumers_reject_unhashable_fields_before_mode_membership(self):
        api = PublicationRaceAPI()
        api.trees[api.base_tree][0]["mode"] = []
        with self.assertRaisesRegex(CodingError, "GitHub source tree contains an invalid entry"):
            github_coding.remote_source(api=api)

        api = PublicationRaceAPI()
        api.trees[api.base_tree][0]["mode"] = {}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "pinned source tree contains an invalid entry"):
                github_coding.publish_snapshot(
                    123, api.base, {
                        "app.py": "from chat import respond\n",
                        "chat.py": "def respond(): return 'updated'\n",
                        "scripts/check.py": "pass\n",
                    }, approved_base_branch="main", approved_base_sha=api.base,
                )

        api = PublicationRaceAPI()
        self.publish_fixture(api)
        api.trees[api.published_tree][0]["mode"] = []
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "deterministic publication branch contains an invalid tree entry"):
                github_coding.publish_snapshot(
                    123, api.base, {
                        "app.py": "from chat import respond\n",
                        "chat.py": "def respond(): return 'updated'\n",
                        "scripts/check.py": "pass\n",
                    }, approved_base_branch="main", approved_base_sha=api.base,
                )

    def test_selected_symlink_modes_remain_rejected_by_source_consumers(self):
        api = PublicationRaceAPI()
        api.trees[api.base_tree][0]["mode"] = "120000"
        with self.assertRaisesRegex(CodingError, "selected symlink or unsupported object"):
            github_coding.remote_source(api=api)

        api = PublicationRaceAPI()
        api.trees[api.base_tree][0]["mode"] = "120000"
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            with self.assertRaisesRegex(CodingError, "pinned source contains an unsupported selected object"):
                github_coding.publish_snapshot(
                    123, api.base, {
                        "app.py": "from chat import respond\n",
                        "chat.py": "def respond(): return 'updated'\n",
                        "scripts/check.py": "pass\n",
                    }, approved_base_branch="main", approved_base_sha=api.base,
                )

    def test_publish_round_trip_preserves_directory_and_submodule_entries(self):
        api = PublicationRaceAPI()
        directory = {"path": "vendor", "type": "tree", "mode": "040000", "sha": "f" * 40}
        submodule = {"path": "vendor/dependency", "type": "commit", "mode": "160000", "sha": "1" * 40}
        api.trees[api.base_tree].extend([directory, submodule])
        _revision, snapshot = github_coding.remote_source(api=api)
        self.assertEqual(set(snapshot), {"app.py", "chat.py", "scripts/check.py"})
        first = self.publish_fixture(api)
        second = self.publish_fixture(api)
        self.assertEqual(first, second)
        self.assertIn(directory, api.trees[api.published_tree])
        self.assertIn(submodule, api.trees[api.published_tree])

    def test_publication_write_response_shapes_fail_closed_at_each_stage(self):
        root_payloads = [
            ([], "list"), (None, "null"), ("shape-response-secret-marker", "string"),
            (17, "integer"), (True, "boolean"),
        ]
        stages = ("blob", "tree", "commit", "ref")
        diagnostics = {
            "blob": "GitHub did not create a valid source blob.",
            "tree": "GitHub did not create a valid source tree.",
            "commit": "GitHub did not create a valid commit.",
        }
        for stage_index, stage in enumerate(stages):
            cases = [(payload, label, None) for payload, label in root_payloads]
            if stage in {"blob", "tree", "commit"}:
                cases.append(({"sha": []}, "nested SHA array", diagnostics[stage]))
            else:
                cases.extend([
                    ({"object": []}, "nested object array", "GitHub returned invalid publication reference metadata."),
                    ({"object": {"sha": []}}, "nested SHA array", "GitHub returned a publication reference that does not match the created commit."),
                    ({"object": {"sha": "f" * 40}}, "mismatched SHA", "GitHub returned a publication reference that does not match the created commit."),
                ])
            for payload, label, explicit_diagnostic in cases:
                with self.subTest(stage=stage, payload=label):
                    transport, requests, writes, base_sha, after, _commit_sha = self.publication_mock_transport(
                        invalid_stage=stage, invalid_payload=payload,
                    )
                    real_api = github_coding.GitHubAPI
                    with patch("github_coding._saved_token", return_value="fixture-token"), \
                         patch("github_coding.GitHubAPI", side_effect=lambda token: real_api(token, transport=transport)):
                        with self.assertRaises(CodingError) as raised:
                            github_coding.publish_snapshot(
                                123, base_sha, after,
                                approved_base_branch="main", approved_base_sha=base_sha,
                            )
                    expected = explicit_diagnostic or (
                        "GitHub returned an invalid publication reference response." if stage == "ref"
                        else diagnostics[stage]
                    )
                    self.assertEqual(str(raised.exception), expected)
                    self.assertNotIn("shape-response-secret-marker", str(raised.exception))
                    self.assertEqual(writes, list(stages[:stage_index + 1]))
                    self.assertFalse(any(method == "DELETE" for method, _ in requests))

    def test_publication_ref_sha_mismatch_recovers_only_from_independent_verified_read(self):
        # The POST response is deliberately wrong, but the server's independent
        # GET ref read reports the commit actually created by the server.
        transport, _requests, writes, base_sha, after, commit_sha = self.publication_mock_transport(
            persist_ref=True, ref_response_sha="f" * 40,
        )
        real_api = github_coding.GitHubAPI
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", side_effect=lambda token: real_api(token, transport=transport)):
            result = github_coding.publish_snapshot(
                123, base_sha, after,
                approved_base_branch="main", approved_base_sha=base_sha,
            )
        self.assertEqual(result["commit_sha"], commit_sha)
        self.assertEqual(writes, ["blob", "tree", "commit", "ref"])

    def test_publish_rejects_corrupted_base_blob_using_real_github_api_transport(self):
        base_sha = "a" * 40
        tree_sha = "b" * 40
        original = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
        }
        entries = []
        blob_payloads = {}
        for path, content in original.items():
            raw = content.encode("utf-8")
            sha = _git_blob_sha(raw)
            entries.append({
                "path": path, "type": "blob", "mode": "100644",
                "sha": sha, "size": len(raw),
            })
            blob_payloads[sha] = {
                "encoding": "base64",
                "content": base64.b64encode(raw).decode("ascii"),
                "sha": sha,
                "size": len(raw),
            }
        # Keep GitHub's metadata pinned to the original object but substitute
        # bytes that are valid UTF-8 and Base64. Only a real Git blob hash check
        # detects this corruption.
        chat_entry = next(entry for entry in entries if entry["path"] == "chat.py")
        corrupted = b"def respond(): return 'evil'\n"
        blob_payloads[chat_entry["sha"]]["content"] = base64.b64encode(corrupted).decode("ascii")

        observed = []

        def handler(request):
            observed.append((request.method, request.url.path))
            path = request.url.path
            if path == f"/repos/{github_coding.REPOSITORY}":
                return httpx.Response(200, json={
                    "full_name": github_coding.REPOSITORY, "default_branch": "main",
                })
            if path.endswith("/git/ref/heads/main"):
                return httpx.Response(200, json={"object": {"sha": base_sha}})
            if path.endswith("/git/commits/" + base_sha):
                return httpx.Response(200, json={
                    "sha": base_sha, "tree": {"sha": tree_sha}, "parents": [],
                })
            if path.endswith("/git/trees/" + tree_sha):
                return httpx.Response(200, json={"truncated": False, "tree": entries})
            if "/git/blobs/" in path:
                sha = path.rsplit("/", 1)[-1]
                if sha in blob_payloads:
                    return httpx.Response(200, json=blob_payloads[sha])
            return httpx.Response(404, json={"message": "not found"})

        real_api = github_coding.GitHubAPI
        transport = httpx.MockTransport(handler)
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", side_effect=lambda token: real_api(token, transport=transport)):
            changed = {**original, "chat.py": "def respond(): return 'updated'\n"}
            with self.assertRaisesRegex(CodingError, r"chat\.py.*SHA mismatch"):
                github_coding.publish_snapshot(
                    123, base_sha, changed,
                    approved_base_branch="main", approved_base_sha=base_sha,
                )

        self.assertTrue(any(path.endswith("/git/blobs/" + chat_entry["sha"])
                            for method, path in observed if method == "GET"))
        self.assertFalse(any(method == "POST" for method, _ in observed))

    def test_remote_source_fails_atomically_when_a_later_blob_is_corrupted(self):
        contents = {
            "app.py": "first valid file\n",
            "chat.py": "second file with corruption\n",
            "scripts/check.py": "third file must not be read\n",
        }
        transport, blob_paths = self.remote_source_transport(contents, corrupt_path="chat.py")
        with github_coding.GitHubAPI("x" * 40, transport=transport) as api:
            returned_snapshot = None
            with self.assertRaisesRegex(CodingError, r"chat\.py.*SHA mismatch"):
                returned_snapshot = github_coding.remote_source(api=api)
        self.assertIsNone(returned_snapshot)
        self.assertEqual(blob_paths, ["app.py", "chat.py"])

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

    def publication_mock_transport(
        self, *, invalid_stage=None, invalid_payload=None, persist_ref=False, ref_response_sha=None,
    ):
        """Build a real-GitHubAPI transport for every publication write boundary."""
        base_sha, base_tree_sha = "a" * 40, "b" * 40
        created_tree_sha, created_commit_sha = "d" * 40, "e" * 40
        original = {
            "app.py": "from chat import respond\n",
            "chat.py": "def respond(): return 'base'\n",
            "scripts/check.py": "pass\n",
            ".env": "TOKEN=fixture-secret\n",
        }
        after = {
            "app.py": original["app.py"],
            "chat.py": "def respond(): return 'updated'\n",
            "scripts/check.py": original["scripts/check.py"],
        }
        blob_records, base_entries = {}, []
        for path, content in original.items():
            raw = content.encode("utf-8")
            sha = self.git_blob_sha(raw)
            blob_records[sha] = {
                "encoding": "base64", "content": base64.b64encode(raw).decode("ascii"),
                "sha": sha, "size": len(raw),
            }
            base_entries.append({
                "path": path, "type": "blob", "mode": "100644", "sha": sha, "size": len(raw),
            })
        updated_raw = after["chat.py"].encode("utf-8")
        updated_sha = self.git_blob_sha(updated_raw)
        blob_records[updated_sha] = {
            "encoding": "base64", "content": base64.b64encode(updated_raw).decode("ascii"),
            "sha": updated_sha, "size": len(updated_raw),
        }
        published_entries = [dict(entry) for entry in base_entries]
        updated_entry = next(entry for entry in published_entries if entry["path"] == "chat.py")
        updated_entry.update({"sha": updated_sha, "size": len(updated_raw)})
        branches, requests, writes = {}, [], []
        prefix = f"/repos/{github_coding.REPOSITORY}"

        def response(payload):
            if payload is None:
                return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})
            return httpx.Response(200, json=payload)

        def handler(request):
            path, method = request.url.path, request.method
            requests.append((method, path))

            if method == "GET" and path == prefix:
                return httpx.Response(200, json={
                    "full_name": github_coding.REPOSITORY, "default_branch": "main", "private": True,
                })
            if method == "GET" and path.startswith(prefix + "/git/ref/heads/"):
                branch = unquote(path[len(prefix + "/git/ref/heads/"):])
                sha = base_sha if branch == "main" else branches.get(branch)
                if sha is None:
                    return httpx.Response(404)
                return httpx.Response(200, json={"ref": "refs/heads/" + branch, "object": {"sha": sha}})
            if method == "GET" and path == prefix + f"/git/commits/{base_sha}":
                return httpx.Response(200, json={
                    "sha": base_sha, "tree": {"sha": base_tree_sha}, "parents": [],
                })
            if method == "GET" and path == prefix + f"/git/commits/{created_commit_sha}":
                return httpx.Response(200, json={
                    "sha": created_commit_sha, "tree": {"sha": created_tree_sha},
                    "parents": [{"sha": base_sha}],
                })
            if method == "GET" and path == prefix + f"/git/trees/{base_tree_sha}":
                return httpx.Response(200, json={"truncated": False, "tree": base_entries})
            if method == "GET" and path == prefix + f"/git/trees/{created_tree_sha}":
                return httpx.Response(200, json={"truncated": False, "tree": published_entries})
            if method == "GET" and path.startswith(prefix + "/git/blobs/"):
                sha = path.rsplit("/", 1)[-1]
                if sha in blob_records:
                    return httpx.Response(200, json=blob_records[sha])
                return httpx.Response(404)

            write_stage = None
            if method == "POST" and path == prefix + "/git/blobs":
                write_stage = "blob"
            elif method == "POST" and path == prefix + "/git/trees":
                write_stage = "tree"
            elif method == "POST" and path == prefix + "/git/commits":
                write_stage = "commit"
            elif method == "POST" and path == prefix + "/git/refs":
                write_stage = "ref"
            if write_stage is not None:
                writes.append(write_stage)
                if write_stage == invalid_stage:
                    return response(invalid_payload)
                if write_stage == "blob":
                    return httpx.Response(201, json={"sha": updated_sha})
                if write_stage == "tree":
                    return httpx.Response(201, json={"sha": created_tree_sha})
                if write_stage == "commit":
                    return httpx.Response(201, json={"sha": created_commit_sha})
                branch = request.read().decode("utf-8")
                payload = json.loads(branch)
                branch_name = payload["ref"].removeprefix("refs/heads/")
                if persist_ref:
                    branches[branch_name] = created_commit_sha
                return httpx.Response(201, json={
                    "ref": payload["ref"],
                    "object": {"sha": ref_response_sha or created_commit_sha},
                })
            return httpx.Response(404)

        return httpx.MockTransport(handler), requests, writes, base_sha, after, created_commit_sha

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
                    sha = _git_blob_sha(content.encode())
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

            def blob(self, sha, size, *, path=None):
                return self.blobs[sha]

            def request(self, method, path, payload=None, **kwargs):
                self.requests.append((method, path, payload))
                if path.endswith("/git/blobs"):
                    import base64
                    content = base64.b64decode(payload["content"]).decode("utf-8")
                    sha = _git_blob_sha(content.encode())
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
                    sha = _git_blob_sha(content.encode())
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

            def blob(self, sha, size, *, path=None):
                return self.blobs[sha]

            def request(self, method, path, payload=None, **kwargs):
                if path.endswith("/git/blobs"):
                    import base64
                    content = base64.b64decode(payload["content"]).decode("utf-8")
                    sha = _git_blob_sha(content.encode())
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
            api.blobs[chat_entry["sha"]] = "def respond(): return 'corrupt'\n"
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
        page_one[1]["head"]["ref"], page_one[1]["base"]["ref"] = publication["branch"], "release/other"
        api.existing_pr_pages = {1: page_one, 2: [self.matching_pr(publication, number=200)]}
        with patch("github_coding._saved_token", return_value="fixture-token"), \
             patch("github_coding.GitHubAPI", return_value=api):
            result = github_coding.open_pull_request(123, publication)
        self.assertEqual(result["number"], 200)
        self.assertIsNone(api.pr_payload)
        self.assertEqual([method for method, _, _ in api.requests], ["GET", "GET", "GET"])

    def test_draft_pr_lookup_rejects_malformed_full_page_before_requesting_next_page(self):
        invalid_items = [
            (None, "GitHub returned an invalid pull-request lookup entry."),
            ([], "GitHub returned an invalid pull-request lookup entry."),
            ("shape-response-secret-marker", "GitHub returned an invalid pull-request lookup entry."),
            (17, "GitHub returned an invalid pull-request lookup entry."),
            ({"head": [], "base": {"ref": "main"}}, "GitHub returned incomplete pull-request identity metadata."),
            ({"head": {"ref": []}, "base": {"ref": "main"}}, "GitHub returned incomplete pull-request identity metadata."),
            ({"head": {"ref": "other"}, "base": []}, "GitHub returned incomplete pull-request identity metadata."),
        ]
        for invalid_item, diagnostic in invalid_items:
            with self.subTest(entry_type=type(invalid_item).__name__, diagnostic=diagnostic):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                page_one = [self.matching_pr(
                    publication, number=index + 1,
                    head={"ref": "another-branch", "sha": publication["commit_sha"],
                          "repo": {"full_name": github_coding.REPOSITORY}},
                ) for index in range(100)]
                page_one[57] = invalid_item
                api = self.FakeAPI(base, commit, parent)
                api.existing_pr_pages = {1: page_one, 2: [self.matching_pr(publication, number=200)]}
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaises(CodingError) as raised:
                        github_coding.open_pull_request(123, publication)
                self.assertEqual(str(raised.exception), diagnostic)
                self.assertNotIn("shape-response-secret-marker", str(raised.exception))
                self.assertEqual([method for method, _, _ in api.requests], ["GET"])
                self.assertIsNone(api.pr_payload)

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

    def test_draft_pr_creation_rejects_non_object_root_responses(self):
        invalid_roots = [[], None, "shape-response-secret-marker", 17, True]
        for invalid in invalid_roots:
            with self.subTest(root_type=type(invalid).__name__):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                original_request = api.request

                def malformed_create_response(method, path, payload=None, **kwargs):
                    result = original_request(method, path, payload, **kwargs)
                    if method == "POST" and path.endswith("/pulls"):
                        return invalid
                    return result

                api.request = malformed_create_response
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaisesRegex(
                        CodingError, "created a pull request but returned an invalid response"
                    ) as raised:
                        github_coding.open_pull_request(123, publication, "Approved summary")
                self.assertNotIn("shape-response-secret-marker", str(raised.exception))
                self.assertEqual([method for method, _, _ in api.requests], ["GET", "POST"])

    def test_existing_pr_final_state_rejects_non_object_root_responses(self):
        invalid_roots = [[], None, "shape-response-secret-marker", 17, True]
        for invalid in invalid_roots:
            with self.subTest(root_type=type(invalid).__name__):
                publication, base, commit, parent = self.publication({"status": "passed", "exit_code": 0})
                api = self.FakeAPI(base, commit, parent)
                api.existing_prs = [self.matching_pr(publication)]
                original_request = api.request

                def malformed_final_response(method, path, payload=None, **kwargs):
                    result = original_request(method, path, payload, **kwargs)
                    if method == "GET" and path.endswith("/pulls/27") and "?" not in path:
                        return invalid
                    return result

                api.request = malformed_final_response
                with patch("github_coding._saved_token", return_value="fixture-token"), \
                     patch("github_coding.GitHubAPI", return_value=api):
                    with self.assertRaisesRegex(
                        CodingError, "invalid final pull-request state response"
                    ) as raised:
                        github_coding.open_pull_request(123, publication, "Approved summary")
                self.assertNotIn("shape-response-secret-marker", str(raised.exception))
                self.assertEqual([method for method, _, _ in api.requests], ["GET", "GET"])
                self.assertIsNone(api.pr_payload)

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
        api.request.return_value = {"name": "README.md"}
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


    def _assert_json_endpoint_rejects(self, payload, call, diagnostic):
        requests = []

        def handler(request):
            requests.append(request)
            if payload is None:
                return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})
            return httpx.Response(200, json=payload)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            with self.assertRaises(CodingError) as raised:
                call(api)
        self.assertEqual(str(raised.exception), diagnostic)
        self.assertNotIn("shape-response-secret-marker", str(raised.exception))
        return requests

    def test_object_endpoints_reject_list_null_string_and_numeric_roots(self):
        revision = "a" * 40
        cases = [
            ("repository", lambda api: api.repository(), "GitHub returned an invalid repository response."),
            ("ref", lambda api: api.ref("main"), "GitHub returned an invalid branch reference response."),
            ("optional ref", lambda api: api.ref_optional("main"), "GitHub returned an invalid branch reference response."),
            ("issue", lambda api: api.issue(7), "GitHub returned an invalid issue response."),
            ("commit", lambda api: api.commit(revision), "GitHub returned an invalid commit response."),
            ("tree", lambda api: api.tree("b" * 40), "GitHub returned an invalid tree response."),
            ("pull request", lambda api: api.pull_request(7), "GitHub returned an invalid pull-request response."),
        ]
        invalid_roots = [([], "list"), (None, "null"), ("shape-response-secret-marker", "string"), (17, "number")]
        for endpoint, call, diagnostic in cases:
            for payload, label in invalid_roots:
                with self.subTest(endpoint=endpoint, root=label):
                    requests = self._assert_json_endpoint_rejects(payload, call, diagnostic)
                    self.assertEqual(len(requests), 1)

    def test_ref_optional_distinguishes_a_confirmed_404_from_json_null(self):
        def not_found_handler(request):
            return httpx.Response(404)

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(not_found_handler)) as api:
            self.assertIsNone(api.ref_optional("missing"))

        requests = self._assert_json_endpoint_rejects(
            None, lambda api: api.ref_optional("main"),
            "GitHub returned an invalid branch reference response.",
        )
        self.assertEqual(len(requests), 1)

    def test_ref_and_commit_reject_unexpected_nested_object_types(self):
        revision = "a" * 40
        invalid_nested = [None, [], "shape-response-secret-marker", 17]
        for nested in invalid_nested:
            with self.subTest(endpoint="ref", nested_type=type(nested).__name__):
                self._assert_json_endpoint_rejects(
                    {"object": nested}, lambda api: api.ref("main"),
                    "GitHub returned invalid branch reference metadata.",
                )
            with self.subTest(endpoint="commit", nested_type=type(nested).__name__):
                self._assert_json_endpoint_rejects(
                    {"sha": revision, "tree": nested}, lambda api: api.commit(revision),
                    "GitHub returned invalid commit tree metadata.",
                )

    def test_pull_request_rejects_unexpected_nested_base_and_head_types(self):
        invalid_nested = [None, [], "shape-response-secret-marker", 17]
        for field in ("base", "head"):
            for nested in invalid_nested:
                with self.subTest(field=field, nested_type=type(nested).__name__):
                    payload = {"base": {"ref": "main"}, "head": {"ref": "feature"}}
                    payload[field] = nested
                    requests = self._assert_json_endpoint_rejects(
                        payload, lambda api: api.pull_request(7),
                        "GitHub returned incomplete pull-request metadata.",
                    )
                    self.assertEqual(len(requests), 1, "invalid metadata must fail before requesting files")

    def test_repository_tree_and_pull_request_fields_reject_wrong_shapes(self):
        self._assert_json_endpoint_rejects(
            {"full_name": 17, "default_branch": "main"}, lambda api: api.repository(),
            "GitHub returned an unexpected repository.",
        )
        self._assert_json_endpoint_rejects(
            {"tree": [None]}, lambda api: api.tree("b" * 40),
            "GitHub source tree contains an invalid entry.",
        )
        self._assert_json_endpoint_rejects(
            {"base": {"ref": "main"}, "head": {"ref": "feature"},
             "body": {"secret": "shape-response-secret-marker"}},
            lambda api: api.pull_request(7),
            "GitHub returned an invalid pull-request body.",
        )

    def test_branch_list_rejects_non_object_entries_and_nested_commit_types(self):
        for entry in (None, [], "shape-response-secret-marker", 17):
            with self.subTest(entry_type=type(entry).__name__):
                self._assert_json_endpoint_rejects(
                    [entry], lambda api: api.list_branches(),
                    "GitHub returned an invalid branch list entry.",
                )
        self._assert_json_endpoint_rejects(
            [{"name": "main", "commit": []}], lambda api: api.list_branches(),
            "GitHub returned invalid branch commit metadata.",
        )

    def test_pull_request_files_reject_non_array_roots_and_non_object_entries(self):
        valid_pr = {"title": "T", "body": "B", "base": {"ref": "main"},
                    "head": {"ref": "feature"}}
        invalid_roots = (None, "shape-response-secret-marker", 17, {})
        for payload in invalid_roots:
            with self.subTest(files_root=type(payload).__name__):
                def handler(request):
                    if request.url.path.endswith("/files"):
                        if payload is None:
                            return httpx.Response(200, content=b"null", headers={"Content-Type": "application/json"})
                        return httpx.Response(200, json=payload)
                    return httpx.Response(200, json=valid_pr)
                with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
                    with self.assertRaises(CodingError) as raised:
                        api.pull_request(7)
                self.assertEqual(str(raised.exception), "GitHub returned an invalid pull-request file list.")
                self.assertNotIn("shape-response-secret-marker", str(raised.exception))

        for entry in (None, [], "shape-response-secret-marker", 17):
            with self.subTest(file_entry_type=type(entry).__name__):
                def handler(request):
                    if request.url.path.endswith("/files"):
                        return httpx.Response(200, json=[entry])
                    return httpx.Response(200, json=valid_pr)
                with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
                    with self.assertRaises(CodingError) as raised:
                        api.pull_request(7)
                self.assertEqual(str(raised.exception), "GitHub returned an invalid pull-request file entry.")
                self.assertNotIn("shape-response-secret-marker", str(raised.exception))

    def test_valid_object_and_array_endpoint_shapes_remain_supported(self):
        revision, tree_sha = "a" * 40, "b" * 40
        prefix = f"/repos/{github_coding.REPOSITORY}"
        responses = {
            prefix: {"full_name": github_coding.REPOSITORY, "default_branch": "main", "private": True},
            prefix + "/git/ref/heads/main": {"object": {"sha": revision}},
            prefix + "/issues/7": {"number": 7, "title": "Issue", "body": "Details", "state": "open"},
            prefix + f"/git/commits/{revision}": {"sha": revision, "tree": {"sha": tree_sha}},
            prefix + f"/git/trees/{tree_sha}": {
                "tree": [{"path": "app.py", "mode": "100644", "type": "blob", "sha": "c" * 40, "size": 0}],
                "truncated": False,
            },
            prefix + "/branches": [{"name": "main", "commit": {"sha": revision}}],
            prefix + "/pulls/7": {"title": "PR", "body": "Description", "base": {"ref": "main"},
                                   "head": {"ref": "feature"}},
            prefix + "/pulls/7/files": [{"filename": "app.py", "status": "modified",
                                         "additions": 2, "deletions": 1}],
        }

        def handler(request):
            if request.url.path not in responses:
                raise AssertionError(f"Unexpected endpoint: {request.url.path}")
            return httpx.Response(200, json=responses[request.url.path])

        with github_coding.GitHubAPI("x" * 40, transport=httpx.MockTransport(handler)) as api:
            self.assertEqual(api.repository()["default_branch"], "main")
            self.assertEqual(api.ref("main"), revision)
            self.assertEqual(api.ref_optional("main"), revision)
            self.assertEqual(api.issue(7)["title"], "Issue")
            self.assertEqual(api.commit(revision)["tree"]["sha"], tree_sha)
            self.assertEqual(api.tree(tree_sha)[0]["path"], "app.py")
            self.assertEqual(api.list_branches(), [{"name": "main", "sha": revision}])
            pull = api.pull_request(7)
            self.assertEqual(pull["base"], "main")
            self.assertEqual(pull["head"], "feature")
            self.assertEqual(pull["changed_files"][0]["path"], "app.py")


    def test_draft_pr_lookup_rejects_malformed_branch_references_before_pagination(self):
        diagnostic = "GitHub returned incomplete pull-request identity metadata."
        marker = "lookup-response-secret-marker"
        malformed_refs = [
            ("null value", None),
            ("array value", [marker]),
            ("object value", {"untrusted": marker}),
            ("numeric value", 17),
            ("boolean value", True),
            ("empty", ""),
            ("whitespace-only", " \t"),
            ("ASCII space", marker + " branch"),
            ("tab", marker + "\tbranch"),
            ("newline", marker + "\nbranch"),
            ("carriage return", marker + "\rbranch"),
            ("leading whitespace", " " + marker),
            ("trailing whitespace", marker + " "),
            ("leading slash", "/" + marker + "/branch"),
            ("trailing slash", marker + "/"),
            ("repeated slash", marker + "//branch"),
            ("traversal sequence", marker + "..branch"),
            ("dot component", marker + "/./branch"),
            ("parent component", marker + "/../branch"),
            ("tilde", marker + "~branch"),
            ("caret", marker + "^branch"),
            ("colon", marker + ":branch"),
            ("question mark", marker + "?branch"),
            ("asterisk", marker + "*branch"),
            ("opening bracket", marker + "[branch"),
            ("backslash", marker + "\\branch"),
            ("at-brace", marker + "@{branch"),
            ("dot-leading component", marker + "/.hidden"),
            ("trailing dot", marker + "."),
            ("lock suffix", marker + ".lock"),
            ("single at", "@"),
        ]
        malformed_refs.extend(
            (f"C0 control U+{codepoint:04X}", marker + chr(codepoint) + "branch")
            for codepoint in range(0x20)
        )
        malformed_refs.append(("DEL U+007F", marker + "\x7fbranch"))

        for field in ("head", "base"):
            for case, invalid_ref in malformed_refs:
                with self.subTest(field=field, case=case):
                    publication, base, commit, parent = self.publication(
                        {"status": "passed", "exit_code": 0}
                    )
                    page_one = [
                        self.matching_pr(
                            publication,
                            number=index + 1,
                            head={
                                "ref": "release/valid-head",
                                "sha": publication["commit_sha"],
                                "repo": {"full_name": github_coding.REPOSITORY},
                            },
                            base={
                                "ref": "release/valid-base",
                                "sha": publication["base_branch_sha"],
                                "repo": {"full_name": github_coding.REPOSITORY},
                            },
                        )
                        for index in range(100)
                    ]
                    page_one[98][field]["ref"] = invalid_ref
                    api = self.FakeAPI(base, commit, parent)
                    api.existing_pr_pages = {
                        1: page_one,
                        2: [self.matching_pr(publication, number=200)],
                    }
                    with (
                        patch("github_coding._saved_token", return_value="fixture-token"),
                        patch("github_coding.GitHubAPI", return_value=api),
                        patch.object(api, "issue", wraps=api.issue) as issue_fetch,
                    ):
                        with self.assertRaises(CodingError) as raised:
                            github_coding.open_pull_request(123, publication)
                        issue_fetch.assert_not_called()

                    self.assertEqual(str(raised.exception), diagnostic)
                    self.assertNotIn(marker, str(raised.exception))
                    self.assertEqual(len(api.requests), 1)
                    method, path, _payload = api.requests[0]
                    self.assertEqual(method, "GET")
                    self.assertIn("&page=1", path)
                    self.assertNotIn("&page=2", path)
                    self.assertFalse(any(method == "POST" for method, _, _ in api.requests))
                    self.assertIsNone(api.pr_payload)


    def test_draft_pr_lookup_accepts_unicode_whitespace_in_head_and_base_refs(self):
        unicode_whitespace = (
            "\u00a0",  # NO-BREAK SPACE
            "\u2003",  # EM SPACE
            "\u202f",  # NARROW NO-BREAK SPACE
            "\u3000",  # IDEOGRAPHIC SPACE
        )

        for field in ("head", "base"):
            for whitespace in unicode_whitespace:
                codepoint = f"U+{ord(whitespace):04X}"
                with self.subTest(field=field, codepoint=codepoint):
                    publication, base, commit, parent = self.publication(
                        {"status": "passed", "exit_code": 0}
                    )
                    page_one = [
                        self.matching_pr(
                            publication,
                            number=index + 1,
                            head={
                                "ref": "release/valid-head",
                                "sha": publication["commit_sha"],
                                "repo": {"full_name": github_coding.REPOSITORY},
                            },
                            base={
                                "ref": "release/valid-base",
                                "sha": publication["base_branch_sha"],
                                "repo": {"full_name": github_coding.REPOSITORY},
                            },
                        )
                        for index in range(100)
                    ]
                    differing_ref = f"release/hello{whitespace}world"
                    expected_ref = (
                        publication["branch"] if field == "head"
                        else publication["base_branch"]
                    )
                    self.assertNotEqual(differing_ref, expected_ref)
                    page_one[98][field]["ref"] = differing_ref

                    api = self.FakeAPI(base, commit, parent)
                    api.existing_pr_pages = {
                        1: page_one,
                        2: [self.matching_pr(publication, number=200)],
                    }
                    with (
                        patch("github_coding._saved_token", return_value="fixture-token"),
                        patch("github_coding.GitHubAPI", return_value=api),
                    ):
                        result = github_coding.open_pull_request(123, publication)

                    # The Unicode reference is valid but remains a raw, ordinary
                    # nonmatch; the exact draft on page 2 is the one reused.
                    self.assertEqual(result["number"], 200)
                    self.assertEqual(
                        [method for method, _, _ in api.requests],
                        ["GET", "GET", "GET"],
                    )
                    self.assertIsNone(api.pr_payload)

if __name__ == "__main__":
    unittest.main()

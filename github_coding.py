"""Trusted GitHub broker for the local coding workflow."""
import base64
import binascii
import hashlib
import json
import re
import uuid
from urllib.parse import quote
import httpx
from coding_checkpoints import validate_verification
from coding_sandbox.policy import allowed_source, MAX_FILE_BYTES, MAX_SOURCE_BYTES, MAX_FILES
from provider_keychain import KeychainError, delete_saved_credential, keychain_supported, read_saved_credential, save_saved_credential
from terminal_runner import CodingError, verified_snapshot

REPOSITORY = "Yang-128/my-ai-agent"
API_BASE = "https://api.github.com"
MAX_TREE_ENTRIES = 8000
MAX_GITHUB_RESPONSE_BYTES = 8_000_000
MAX_RESPONSE_CHUNK_BYTES = 64 * 1024
MAX_JSON_NESTING = 128
MAX_JSON_STRUCTURE_UNITS = 250_000
TOKEN_ACCOUNT = "github"
_BLOB_SHA_PATTERN = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
_BLOB_WHITESPACE = str.maketrans("", "", " \t\r\n")
_NOT_FOUND = object()


def _blob_failure(path, expected_sha, category):
    """Build a bounded diagnostic without including response data or credentials."""
    safe_path = path if allowed_source(path) else "<invalid-path>"
    if isinstance(expected_sha, str) and _BLOB_SHA_PATTERN.fullmatch(expected_sha):
        short_sha = expected_sha[:12] + "…"
    else:
        short_sha = "<invalid>"
    return CodingError(
        f"GitHub source blob for {safe_path} (expected SHA {short_sha}): {category}."
    )


def _require_json_object(value, diagnostic):
    """Require an endpoint's JSON root or nested member to be an object."""
    if not isinstance(value, dict):
        raise CodingError(diagnostic)
    return value


def _require_json_array(value, diagnostic):
    """Require an endpoint's JSON root or nested member to be an array."""
    if not isinstance(value, list):
        raise CodingError(diagnostic)
    return value


_TREE_ENTRY_MODES = {
    "blob": frozenset({"100644", "100755", "120000"}),
    "tree": frozenset({"040000"}),
    "commit": frozenset({"160000"}),
}


def _validate_tree_entry(entry, diagnostic):
    """Validate Git tree metadata before consumers inspect or compare fields."""
    if not isinstance(entry, dict):
        raise CodingError(diagnostic)

    path = entry.get("path")
    if (not isinstance(path, str) or not path or "\x00" in path
            or path.startswith("/")
            or any(part in {"", ".", ".."} for part in path.split("/"))):
        raise CodingError(diagnostic)

    object_type = entry.get("type")
    mode = entry.get("mode")
    if (not isinstance(object_type, str) or object_type not in _TREE_ENTRY_MODES
            or not isinstance(mode, str) or mode not in _TREE_ENTRY_MODES[object_type]):
        raise CodingError(diagnostic)

    sha = entry.get("sha")
    if not isinstance(sha, str) or not _BLOB_SHA_PATTERN.fullmatch(sha):
        raise CodingError(diagnostic)

    if object_type == "blob":
        size = entry.get("size")
        if type(size) is not int or size < 0:
            raise CodingError(diagnostic)
    elif "size" in entry:
        size = entry.get("size")
        if type(size) is not int or size < 0:
            raise CodingError(diagnostic)

    return entry


def _append_bounded_chunk(buffer, chunk, limit):
    """Append a response chunk without copying more than the remaining limit.

    A transport may yield a single chunk much larger than the application's
    response budget. Inspect its length before extending the accumulator, then
    copy accepted data in bounded slices rather than duplicating the whole chunk.
    """
    view = memoryview(chunk)
    if view.nbytes > limit - len(buffer):
        raise CodingError("GitHub response exceeded the size limit.")
    for offset in range(0, view.nbytes, MAX_RESPONSE_CHUNK_BYTES):
        buffer.extend(view[offset:offset + MAX_RESPONSE_CHUNK_BYTES])


def _validate_json_structure(raw):
    """Bound JSON nesting and aggregate structure before object construction.

    This is a small lexical preflight, not a replacement JSON parser. It skips
    quoted strings (including escaped quotes), caps container nesting, and
    counts structural separators as a conservative proxy for constructed
    nodes. ``json.loads`` remains responsible for complete syntax validation.
    """
    depth = 0
    units = 0
    in_string = False
    escaped = False
    for value in raw:
        if in_string:
            if escaped:
                escaped = False
            elif value == 0x5C:  # backslash
                escaped = True
            elif value == 0x22:  # quote
                in_string = False
            continue

        if value == 0x22:
            in_string = True
        elif value in (0x5B, 0x7B):  # [ {
            depth += 1
            units += 1
            if depth > MAX_JSON_NESTING:
                raise CodingError("GitHub response JSON nesting exceeded the limit.")
        elif value in (0x5D, 0x7D):  # ] }
            depth -= 1
        elif value == 0x3A:  # : (object member: key and value)
            units += 2
        elif value == 0x2C:  # , (next array item or object member)
            units += 1

        if units > MAX_JSON_STRUCTURE_UNITS:
            raise CodingError("GitHub response JSON structure exceeded the limit.")


class GitHubAPI:
    """Fixed-host REST client. Never follows redirects and bounds response size."""
    def __init__(self, token, *, transport=None):
        if not isinstance(token, str) or not token or not token.isascii():
            raise CodingError("GitHub authentication is unavailable.")
        self.client = httpx.Client(
            timeout=httpx.Timeout(20.0, connect=8.0),
            follow_redirects=False,
            trust_env=False,
            transport=transport,
            headers={
                "Accept": "application/vnd.github+json",
                "Accept-Encoding": "identity",
                "Authorization": "Bearer " + token,
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": "My-AI-Agent-Coding",
            },
        )

    def close(self):
        self.client.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def request(self, method, path, payload=None, *, limit=8_000_000, not_found_ok=False):
        prefix = "/repos/" + REPOSITORY
        if (not isinstance(path, str) or not (path == prefix or path.startswith(prefix + "/"))
                or path.startswith("//") or "://" in path or "\r" in path or "\n" in path):
            raise CodingError("GitHub request path is not allowed.")
        if type(limit) is not int or not 0 <= limit <= MAX_GITHUB_RESPONSE_BYTES:
            raise CodingError("GitHub response limit is invalid.")
        raw = bytearray()
        expected_content_length = None
        try:
            with self.client.stream(method, API_BASE + path, json=payload) as response:
                status = response.status_code
                if status == 401:
                    raise CodingError("GitHub rejected the token. Reconnect with a valid fine-grained token.")
                if status == 403:
                    if (response.headers.get("X-RateLimit-Remaining") == "0"
                            or response.headers.get("Retry-After") is not None):
                        raise CodingError("GitHub API rate limit reached. Try again after its reset.")
                    raise CodingError("GitHub denied this operation. Check repository permissions.")
                if status == 429:
                    raise CodingError("GitHub API rate limit reached. Try again after its reset.")
                if status == 404:
                    if not_found_ok:
                        return _NOT_FOUND
                    raise CodingError("GitHub resource not found or not accessible to this token.")
                if status == 409:
                    raise CodingError("GitHub rejected the operation because repository state changed.")
                if status == 422:
                    raise CodingError("GitHub rejected the requested change. Check for a branch collision.")
                if status < 200 or status >= 300:
                    raise CodingError("GitHub request failed with HTTP " + str(status) + ".")

                # Never let httpx transparently decompress a response before
                # applying our byte budget. We request identity explicitly and
                # reject a server that nevertheless sends compressed content.
                content_encoding = response.headers.get("Content-Encoding", "identity")
                if content_encoding.strip().lower() not in {"", "identity"}:
                    raise CodingError("GitHub response used unsupported content encoding.")

                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    declared_length = content_length.strip()
                    if not re.fullmatch(r"[0-9]+", declared_length):
                        raise CodingError("GitHub returned an invalid response length.")
                    # Compare normalized decimal strings instead of converting
                    # attacker-controlled, potentially huge integers.
                    normalized_length = declared_length.lstrip("0") or "0"
                    limit_text = str(limit)
                    if (len(normalized_length) > len(limit_text)
                            or (len(normalized_length) == len(limit_text)
                                and normalized_length > limit_text)):
                        raise CodingError("GitHub response exceeded the size limit.")
                    expected_content_length = int(normalized_length)

                # iter_raw() bypasses automatic content decoding. Mock/custom
                # transports may return an already-materialized response; in
                # that case its identity-encoded body is already bounded by the
                # checks above and is still checked before a second copy.
                if response.is_stream_consumed:
                    _append_bounded_chunk(raw, response.content, limit)
                else:
                    # HTTPX exposes no public option to tune the lower-level
                    # socket read size. Its default sync HTTP/1.1 transport
                    # currently reads in <=64 KiB blocks, but custom transports
                    # may yield larger chunks. The application checks each
                    # yielded chunk before copying it; it cannot prevent memory
                    # already allocated by the transport itself.
                    # Each source chunk is checked against the remaining
                    # allowance before any of it is copied into our accumulator.
                    for chunk in response.iter_raw():
                        _append_bounded_chunk(raw, chunk, limit)
                if expected_content_length is not None and len(raw) != expected_content_length:
                    raise CodingError("GitHub returned an incomplete response.")
        except CodingError:
            raise
        except (httpx.RemoteProtocolError, httpx.DecodingError):
            raise CodingError("GitHub returned an incomplete response.") from None
        except httpx.RequestError:
            raise CodingError("Could not contact api.github.com. Previous state was preserved.") from None
        try:
            # Preflight object-graph complexity while the response is still a
            # bounded bytearray, before JSON object construction.
            _validate_json_structure(raw)
            # json.loads accepts bytearray directly, avoiding another full-size
            # copy of the already bounded response body.
            return json.loads(raw)
        except RecursionError:
            raise CodingError("GitHub response JSON structure is too deeply nested.") from None
        except (ValueError, UnicodeError):
            raise CodingError("GitHub returned invalid JSON.") from None

    def repository(self):
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}", limit=500_000),
            "GitHub returned an invalid repository response.",
        )
        full_name = value.get("full_name")
        if not isinstance(full_name, str) or full_name.casefold() != REPOSITORY.casefold():
            raise CodingError("GitHub returned an unexpected repository.")
        branch = value.get("default_branch")
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            raise CodingError("GitHub returned an invalid default branch.")
        return {
            "full_name": full_name, "private": bool(value.get("private")),
            "default_branch": branch, "html_url": value.get("html_url", ""),
            "permissions": value.get("permissions") if isinstance(value.get("permissions"), dict) else {},
        }

    def ref(self, branch):
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            raise CodingError("Invalid GitHub branch name.")
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}/git/ref/heads/{quote(branch, safe='')}", limit=100_000),
            "GitHub returned an invalid branch reference response.",
        )
        reference = _require_json_object(
            value.get("object"), "GitHub returned invalid branch reference metadata."
        )
        sha = reference.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", sha):
            raise CodingError("GitHub returned an invalid branch revision.")
        return sha

    def ref_optional(self, branch):
        """Return a branch SHA, or None only when GitHub confirms that the ref is absent."""
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            raise CodingError("Invalid GitHub branch name.")
        value = self.request(
            "GET", f"/repos/{REPOSITORY}/git/ref/heads/{quote(branch, safe='')}",
            limit=100_000, not_found_ok=True,
        )
        if value is _NOT_FOUND:
            return None
        value = _require_json_object(
            value, "GitHub returned an invalid branch reference response."
        )
        reference = _require_json_object(
            value.get("object"), "GitHub returned invalid branch reference metadata."
        )
        sha = reference.get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", sha):
            raise CodingError("GitHub returned an invalid branch revision.")
        return sha

    def issue(self, number):
        if type(number) is not int or not 1 <= number <= 1_000_000:
            raise CodingError("Enter a valid GitHub issue number.")
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}/issues/{number}", limit=200_000),
            "GitHub returned an invalid issue response.",
        )
        if value.get("pull_request") or value.get("number") != number:
            raise CodingError("Select a GitHub issue, not a pull request.")
        title, body = value.get("title"), value.get("body") or ""
        if not isinstance(title, str) or not isinstance(body, str) or len(body) > 35_000:
            raise CodingError("GitHub issue content exceeds the coding workflow limit.")
        if value.get("state") != "open":
            raise CodingError("Select an open GitHub issue.")
        return {"number": number, "title": title, "body": body, "state": value.get("state"),
                "html_url": value.get("html_url", ""), "updated_at": value.get("updated_at", "")}

    def commit(self, revision):
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40,64}", revision):
            raise CodingError("Invalid GitHub source revision.")
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}/git/commits/{revision}", limit=200_000),
            "GitHub returned an invalid commit response.",
        )
        commit_tree = _require_json_object(
            value.get("tree"), "GitHub returned invalid commit tree metadata."
        )
        if value.get("sha") != revision or not isinstance(commit_tree.get("sha"), str):
            raise CodingError("GitHub commit did not match the pinned source revision.")
        return value

    def tree(self, tree_sha):
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}/git/trees/{tree_sha}?recursive=1"),
            "GitHub returned an invalid tree response.",
        )
        entries = _require_json_array(
            value.get("tree"), "GitHub source tree is incomplete or exceeds the limit."
        )
        if value.get("truncated") or not isinstance(entries, list) or len(entries) > MAX_TREE_ENTRIES:
            raise CodingError("GitHub source tree is incomplete or exceeds the limit.")
        for entry in entries:
            _validate_tree_entry(entry, "GitHub source tree contains an invalid entry.")
        return entries

    def blob(self, sha, size, *, path=None):
        """Fetch and verify one Git blob against the pinned tree entry.

        GitHub's JSON representation may wrap Base64 content. Only the four
        explicitly permitted ASCII whitespace characters are removed before
        strict, canonical Base64 validation. The decoded bytes are then checked
        against both size declarations and the Git object ID from the tree.
        """
        display_path = path if isinstance(path, str) else "<unknown>"
        if not isinstance(sha, str) or not _BLOB_SHA_PATTERN.fullmatch(sha):
            raise _blob_failure(display_path, sha, "invalid expected blob SHA")
        if type(size) is not int or size < 0 or size > MAX_FILE_BYTES:
            raise _blob_failure(display_path, sha, "invalid size in the pinned Git tree")

        try:
            value = self.request(
                "GET", f"/repos/{REPOSITORY}/git/blobs/{sha}",
                limit=MAX_FILE_BYTES * 2,
            )
        except CodingError as error:
            # Convert only fixed, host-generated errors into path-aware
            # diagnostics. Never copy GitHub's response body or arbitrary text.
            message = str(error)
            categories = {
                "GitHub rejected the token. Reconnect with a valid fine-grained token.":
                    "GitHub authentication failure (token rejected)",
                "GitHub denied this operation. Check repository permissions.":
                    "GitHub permission failure",
                "GitHub API rate limit reached. Try again after its reset.":
                    "GitHub API rate limit",
                "GitHub resource not found or not accessible to this token.":
                    "GitHub resource unavailable (not found or inaccessible)",
                "GitHub returned invalid JSON.":
                    "incomplete response (invalid or truncated JSON)",
                "GitHub returned an incomplete response.":
                    "incomplete response",
                "GitHub response exceeded the size limit.":
                    "invalid size (blob response exceeds the maximum response size)",
                "Could not contact api.github.com. Previous state was preserved.":
                    "GitHub transport failure",
                "GitHub rejected the operation because repository state changed.":
                    "GitHub request rejected because repository state changed",
                "GitHub rejected the requested change. Check for a branch collision.":
                    "GitHub blob request rejected (HTTP 422)",
            }
            category = categories.get(message)
            if category is None:
                status_match = re.fullmatch(r"GitHub request failed with HTTP ([1-5][0-9]{2})\.", message)
                category = f"GitHub request failed (HTTP {status_match.group(1)})" if status_match else "GitHub API request failed"
            raise _blob_failure(display_path, sha, category) from None

        if not isinstance(value, dict):
            raise _blob_failure(display_path, sha, "incomplete response (expected a blob object)")
        if "truncated" in value and type(value["truncated"]) is not bool:
            raise _blob_failure(display_path, sha, "incomplete response (invalid truncation metadata)")
        if value.get("truncated") is True:
            raise _blob_failure(display_path, sha, "incomplete response (GitHub marked the blob truncated)")
        if "encoding" not in value or value.get("encoding") != "base64":
            raise _blob_failure(display_path, sha, "unsupported encoding")
        if "content" not in value:
            raise _blob_failure(display_path, sha, "missing content")
        content = value["content"]
        if not isinstance(content, str):
            raise _blob_failure(display_path, sha, "non-string content")

        reported_size = value.get("size")
        if (type(reported_size) is not int or reported_size < 0
                or reported_size > MAX_FILE_BYTES or reported_size != size):
            raise _blob_failure(display_path, sha, "invalid size (blob response does not match the pinned tree)")

        reported_sha = value.get("sha")
        if (not isinstance(reported_sha, str)
                or not _BLOB_SHA_PATTERN.fullmatch(reported_sha)
                or reported_sha != sha):
            raise _blob_failure(display_path, sha, "SHA mismatch (blob response differs from the pinned tree)")

        # Do not use permissive Base64 decoding: discard only explicit ASCII
        # space, tab, CR and LF, and reject every other non-Base64 character.
        normalized = content.translate(_BLOB_WHITESPACE)
        expected_encoded_length = 4 * ((size + 2) // 3)
        if len(normalized) != expected_encoded_length:
            if len(normalized) < expected_encoded_length:
                raise _blob_failure(display_path, sha, "incomplete response (Base64 content is shorter than the declared size)")
            raise _blob_failure(display_path, sha, "malformed Base64 (encoded content exceeds the declared size)")
        try:
            raw = base64.b64decode(normalized, validate=True)
        except (ValueError, binascii.Error, TypeError):
            raise _blob_failure(display_path, sha, "malformed Base64") from None
        if base64.b64encode(raw).decode("ascii") != normalized:
            raise _blob_failure(display_path, sha, "malformed Base64 (non-canonical encoding)")
        if len(raw) != size:
            category = "incomplete response" if len(raw) < size else "invalid size"
            raise _blob_failure(display_path, sha, category)

        object_header = f"blob {len(raw)}\0".encode("ascii")
        algorithm = "sha1" if len(sha) == 40 else "sha256"
        actual_sha = hashlib.new(algorithm, object_header + raw).hexdigest()
        if actual_sha != sha:
            raise _blob_failure(display_path, sha, "SHA mismatch (decoded bytes do not match the Git blob object ID)")

        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise _blob_failure(display_path, sha, "decoded blob is not UTF-8 text") from None

    def list_branches(self):
        values = _require_json_array(
            self.request("GET", f"/repos/{REPOSITORY}/branches?per_page=30", limit=1_000_000),
            "GitHub returned an invalid branch list.",
        )
        branches = []
        for item in values[:30]:
            item = _require_json_object(item, "GitHub returned an invalid branch list entry.")
            commit = _require_json_object(
                item.get("commit"), "GitHub returned invalid branch commit metadata."
            )
            branches.append({"name": item.get("name", ""), "sha": commit.get("sha", "")})
        return branches

    def pull_request(self, number):
        if type(number) is not int or not 1 <= number <= 1_000_000:
            raise CodingError("Enter a valid pull request number.")
        value = _require_json_object(
            self.request("GET", f"/repos/{REPOSITORY}/pulls/{number}", limit=200_000),
            "GitHub returned an invalid pull-request response.",
        )
        base = _require_json_object(
            value.get("base"), "GitHub returned incomplete pull-request metadata."
        )
        head = _require_json_object(
            value.get("head"), "GitHub returned incomplete pull-request metadata."
        )
        body = value.get("body") or ""
        if not isinstance(body, str):
            raise CodingError("GitHub returned an invalid pull-request body.")
        files = _require_json_array(
            self.request("GET", f"/repos/{REPOSITORY}/pulls/{number}/files?per_page=50", limit=1_000_000),
            "GitHub returned an invalid pull-request file list.",
        )
        changed_files = []
        for item in files[:50]:
            item = _require_json_object(item, "GitHub returned an invalid pull-request file entry.")
            changed_files.append({
                "path": item.get("filename", ""), "status": item.get("status", ""),
                "additions": item.get("additions", 0), "deletions": item.get("deletions", 0),
            })
        return {
            "number": number, "title": value.get("title", ""), "body": body[:12_000],
            "state": value.get("state", ""), "draft": bool(value.get("draft")),
            "html_url": value.get("html_url", ""), "base": base.get("ref", ""),
            "head": head.get("ref", ""), "changed_files": changed_files,
        }


def _saved_token():
    if not keychain_supported():
        return ""
    try:
        record = read_saved_credential(TOKEN_ACCOUNT)
    except KeychainError:
        raise CodingError("macOS Keychain is unavailable or locked.") from None
    return record.get("key", "") if record else ""


def connect_github(token):
    if not keychain_supported():
        raise CodingError("GitHub token persistence currently requires macOS Keychain.")
    if (not isinstance(token, str) or not 20 <= len(token) <= 512 or not token.isascii()
            or not token.isprintable() or any(char.isspace() for char in token)):
        raise CodingError("Enter a valid GitHub fine-grained personal access token.")
    with GitHubAPI(token) as api:
        repo = api.repository()
        _require_json_object(
            api.request("GET", f"/repos/{REPOSITORY}/contents/README.md?ref={quote(repo['default_branch'], safe='')}",
                        limit=500_000),
            "GitHub returned an invalid repository file response.",
        )
    try:
        save_saved_credential(TOKEN_ACCOUNT, token, "verified")
    except KeychainError:
        raise CodingError("Could not save the GitHub token to macOS Keychain.") from None
    return {"configured": True, "verified": True, "repository": REPOSITORY,
            "default_branch": repo["default_branch"], "private": repo["private"],
            "storage": "macOS Keychain",
            "permissions": "Repository metadata and contents read verified; write permissions are checked when publishing."}


def disconnect_github():
    if keychain_supported():
        try:
            delete_saved_credential(TOKEN_ACCOUNT)
        except KeychainError:
            raise CodingError("Could not remove the GitHub token from macOS Keychain.") from None
    return {"configured": False, "repository": REPOSITORY}


def github_status():
    if not keychain_supported():
        return {"configured": False, "supported": False, "repository": REPOSITORY,
                "message": "GitHub token persistence requires macOS Keychain."}
    token = _saved_token()
    if not token:
        return {"configured": False, "supported": True, "repository": REPOSITORY,
                "message": "Connect a fine-grained token scoped to this repository."}
    with GitHubAPI(token) as api:
        repo = api.repository()
        _require_json_object(
            api.request("GET", f"/repos/{REPOSITORY}/contents/README.md?ref={quote(repo['default_branch'], safe='')}",
                        limit=500_000),
            "GitHub returned an invalid repository file response.",
        )
    return {"configured": True, "verified": True, "supported": True, "repository": REPOSITORY,
            "default_branch": repo["default_branch"], "private": repo["private"], "storage": "macOS Keychain",
            "message": "Repository/source read access verified. Publishing needs Contents: write; PR creation needs Pull requests: write."}


def github_connected():
    return bool(_saved_token())


def fetch_issue(number):
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub to retrieve authenticated issue data.")
    with GitHubAPI(token) as api:
        return api.issue(number)


def remote_source(revision=None, *, api=None):
    """Read allowlisted UTF-8 blobs at one exact remote commit SHA."""
    token = _saved_token()
    if not token and api is None:
        raise CodingError("Connect GitHub before retrieving a remote source snapshot.")
    owner_api = api or GitHubAPI(token)
    close_api = api is None
    try:
        repo = owner_api.repository()
        if revision is None:
            revision = owner_api.ref(repo["default_branch"])
        commit = owner_api.commit(revision)
        files, total = {}, 0
        for entry in owner_api.tree(commit["tree"]["sha"]):
            entry = _validate_tree_entry(entry, "GitHub source tree contains an invalid entry.")
            path = entry["path"]
            if not allowed_source(path):
                continue
            if path in files:
                raise CodingError("GitHub source tree contains a duplicate selected path.")
            if len(files) >= MAX_FILES:
                raise CodingError("GitHub source snapshot exceeds the coding workspace file limit.")
            if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                raise CodingError("GitHub source contains a selected symlink or unsupported object.")
            declared_size = entry.get("size")
            if type(declared_size) is not int or declared_size < 0 or declared_size > MAX_FILE_BYTES:
                raise _blob_failure(path, entry.get("sha"), "invalid size in the pinned Git tree")
            if total + declared_size > MAX_SOURCE_BYTES:
                raise CodingError("GitHub source snapshot exceeds the coding workspace size limit.")
            content = owner_api.blob(entry.get("sha"), declared_size, path=path)
            content_size = len(content.encode("utf-8"))
            if content_size != declared_size:
                raise _blob_failure(path, entry.get("sha"), "invalid size after UTF-8 decoding")
            total += content_size
            files[path] = content
        if not {"app.py", "chat.py", "scripts/check.py"} <= files.keys():
            raise CodingError("The selected GitHub revision is not a supported My AI Agent source tree.")
        return revision, verified_snapshot(files)
    finally:
        if close_api:
            owner_api.close()


def read_pull_request(number):
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub to retrieve pull request context.")
    with GitHubAPI(token) as api:
        return api.pull_request(number)


def list_branches():
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub to retrieve branch context.")
    with GitHubAPI(token) as api:
        return api.list_branches()


def default_branch_identity():
    """Return the current default branch name and exact ref revision."""
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub before approving publication.")
    with GitHubAPI(token) as api:
        repo = api.repository()
        return {"branch": repo["default_branch"], "sha": api.ref(repo["default_branch"])}


def publish_snapshot(issue, revision, after, *, approved_base_branch, approved_base_sha):
    """Publish one immutable snapshot to its deterministic issue branch, reusing it on replay."""
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub before publishing.")
    if type(issue) is not int or not 1 <= issue <= 1_000_000:
        raise CodingError("Invalid issue number.")
    if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40,64}", revision):
        raise CodingError("Invalid GitHub source revision.")
    if (not isinstance(approved_base_branch, str)
            or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", approved_base_branch)
            or not isinstance(approved_base_sha, str)
            or not re.fullmatch(r"[a-f0-9]{40,64}", approved_base_sha)
            or approved_base_sha != revision):
        raise CodingError("The approved base branch identity does not match the pinned source revision.")
    after = verified_snapshot(after)
    raw_snapshot = json.dumps(
        [[path, after[path]] for path in sorted(after)],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    snapshot_digest = hashlib.sha256(
        revision.encode("ascii") + b"\n" + raw_snapshot
    ).hexdigest()
    branch = f"agent/issue-{issue}-{snapshot_digest[:16]}"

    with GitHubAPI(token) as api:
        def validate_approved_base(stage):
            """Re-read both halves of the approved identity at a publication boundary."""
            current_repo = api.repository()
            if current_repo["default_branch"] != approved_base_branch:
                raise CodingError(
                    "The repository default branch changed " + stage
                    + ". No successful publication was confirmed; review GitHub before retrying."
                )
            if api.ref(approved_base_branch) != approved_base_sha:
                raise CodingError(
                    "The approved base branch revision changed " + stage
                    + ". No successful publication was confirmed; review GitHub before retrying."
                )

        validate_approved_base("after publication approval")
        repo = api.repository()
        commit = api.commit(revision)
        original, modes = {}, {}
        original_size = 0
        base_unselected_objects = {}
        base_entries = api.tree(commit["tree"]["sha"])
        for entry in base_entries:
            entry = _validate_tree_entry(entry, "The pinned source tree contains an invalid entry.")
            path = entry["path"]
            if allowed_source(path):
                if path in original or len(original) >= MAX_FILES:
                    raise CodingError("The pinned source tree contains duplicate paths or exceeds the file limit.")
                if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                    raise CodingError("The pinned source contains an unsupported selected object.")
                declared_size = entry.get("size")
                if type(declared_size) is not int or declared_size < 0 or declared_size > MAX_FILE_BYTES:
                    raise _blob_failure(path, entry.get("sha"), "invalid size in the pinned Git tree")
                if original_size + declared_size > MAX_SOURCE_BYTES:
                    raise CodingError("The pinned source tree exceeds the coding workspace size limit.")
                original[path] = api.blob(entry.get("sha"), declared_size, path=path)
                actual_size = len(original[path].encode("utf-8"))
                if actual_size != declared_size:
                    raise _blob_failure(path, entry.get("sha"), "invalid size after UTF-8 decoding")
                original_size += actual_size
                modes[path] = entry["mode"]
            elif entry.get("type") != "tree":
                base_unselected_objects[path] = (
                    entry.get("type"), entry.get("mode"), entry.get("sha")
                )
        if original.get("scripts/check.py") != after.get("scripts/check.py"):
            raise CodingError("The protected standard check runner cannot be published.")
        changed = sorted(path for path in original.keys() | after.keys() if original.get(path) != after.get(path))
        if not changed or len(changed) > 40:
            raise CodingError("There are no changes to publish or too many changed files.")

        def reuse_existing(existing_sha):
            existing_commit = api.commit(existing_sha)
            parents = existing_commit.get("parents")
            if (existing_commit.get("sha") != existing_sha or not isinstance(parents, list)
                    or len(parents) != 1 or not isinstance(parents[0], dict)
                    or parents[0].get("sha") != revision):
                raise CodingError("The deterministic publication branch exists but is not based on the approved source revision.")
            existing_entries = api.tree((existing_commit.get("tree") or {}).get("sha"))
            existing_unselected_objects, existing_allowed_objects = {}, {}
            for entry in existing_entries:
                entry = _validate_tree_entry(
                    entry, "The deterministic publication branch contains an invalid tree entry."
                )
                path = entry["path"]
                if entry["type"] == "tree":
                    continue
                metadata = (entry.get("type"), entry.get("mode"), entry.get("sha"))
                if allowed_source(path):
                    if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                        raise CodingError("The deterministic publication branch contains an unsupported selected object.")
                    existing_allowed_objects[path] = metadata
                else:
                    existing_unselected_objects[path] = metadata
            if existing_unselected_objects != base_unselected_objects:
                raise CodingError("The deterministic publication branch changes files outside the approved source allowlist.")
            if set(existing_allowed_objects) != set(after):
                raise CodingError("The deterministic publication branch does not contain the exact approved file set.")
            for path in after:
                expected_mode = modes.get(path, "100644")
                if existing_allowed_objects[path][1] != expected_mode:
                    raise CodingError("The deterministic publication branch changes a source file mode outside the approved snapshot.")
            existing_revision, existing_files = remote_source(existing_sha, api=api)
            if existing_revision != existing_sha or existing_files != after:
                raise CodingError("The deterministic publication branch exists with different snapshot contents.")
            # The verification above performs several Git object reads. Recheck
            # both the approved base and the visible branch pointer immediately
            # before treating deterministic reuse as a successful publication.
            validate_approved_base("during deterministic publication reuse")
            if api.ref_optional(branch) != existing_sha:
                raise CodingError(
                    "The deterministic publication branch changed during verification. "
                    "No successful publication was confirmed; review GitHub before retrying."
                )
            return {"branch": branch, "commit_sha": existing_sha, "base_sha": revision,
                    "base_branch": approved_base_branch, "base_branch_sha": approved_base_sha,
                    "changed_paths": changed, "url": f"https://github.com/{REPOSITORY}/tree/{branch}",
                    "default_branch": repo["default_branch"]}

        existing_sha = api.ref_optional(branch)
        if existing_sha:
            return reuse_existing(existing_sha)

        tree = []
        for path in changed:
            if path not in after:
                tree.append({"path": path, "mode": modes.get(path, "100644"), "type": "blob", "sha": None})
                continue
            blob = _require_json_object(
                api.request("POST", f"/repos/{REPOSITORY}/git/blobs", {
                    "content": base64.b64encode(after[path].encode("utf-8")).decode("ascii"),
                    "encoding": "base64",
                }, limit=100_000),
                "GitHub did not create a valid source blob.",
            )
            sha = blob.get("sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", sha):
                raise CodingError("GitHub did not create a valid source blob.")
            tree.append({"path": path, "mode": modes.get(path, "100644"), "type": "blob", "sha": sha})
        new_tree = _require_json_object(
            api.request("POST", f"/repos/{REPOSITORY}/git/trees",
                        {"base_tree": commit["tree"]["sha"], "tree": tree}, limit=200_000),
            "GitHub did not create a valid source tree.",
        )
        tree_sha = new_tree.get("sha")
        if not isinstance(tree_sha, str) or not _BLOB_SHA_PATTERN.fullmatch(tree_sha):
            raise CodingError("GitHub did not create a valid source tree.")
        new_commit = _require_json_object(
            api.request("POST", f"/repos/{REPOSITORY}/git/commits", {
                "message": f"coding: implement issue #{issue}", "tree": tree_sha, "parents": [revision],
            }, limit=200_000),
            "GitHub did not create a valid commit.",
        )
        commit_sha = new_commit.get("sha")
        if not isinstance(commit_sha, str) or not _BLOB_SHA_PATTERN.fullmatch(commit_sha):
            raise CodingError("GitHub did not create a valid commit.")

        # Blob/tree/commit creation writes only unreferenced Git objects. The
        # branch ref is the first visible publication effect, so repeat the
        # complete base-identity read at the last possible point before it.
        validate_approved_base("during publication object preparation")
        try:
            created_ref = _require_json_object(api.request("POST", f"/repos/{REPOSITORY}/git/refs", {
                "ref": "refs/heads/" + branch, "sha": commit_sha,
            }, limit=100_000), "GitHub returned an invalid publication reference response.")
            created_object = _require_json_object(
                created_ref.get("object"), "GitHub returned invalid publication reference metadata."
            )
            created_ref_sha = created_object.get("sha")
            if (not isinstance(created_ref_sha, str)
                    or not _BLOB_SHA_PATTERN.fullmatch(created_ref_sha)
                    or created_ref_sha != commit_sha):
                raise CodingError(
                    "GitHub returned a publication reference that does not match the created commit."
                )
        except CodingError as create_error:
            # A second publisher outside this local listener may have created
            # the deterministic ref between lookup and POST. Reuse only if its
            # complete source snapshot, first parent and still-current approved
            # base all match this authorization. A lost response is handled by
            # the same read/verify path; no blind retry or compensating delete.
            try:
                existing_sha = api.ref_optional(branch)
            except CodingError:
                raise CodingError(
                    "GitHub publication ref creation has an uncertain result. "
                    "Inspect the deterministic branch before requesting publication again."
                ) from None
            if not existing_sha:
                raise create_error
            return reuse_existing(existing_sha)

        # GitHub's create-ref endpoint cannot atomically compare the independent
        # default-branch ref with this new branch write. Detect drift immediately
        # afterwards. If it drifted, leave the visible branch untouched: DELETE
        # has no expected-SHA condition, so a read-then-delete could remove a ref
        # another actor moved between those requests.
        validate_approved_base("after the publication branch was created")
        if api.ref_optional(branch) != commit_sha:
            raise CodingError(
                "The publication branch changed during final verification. "
                "No successful publication was confirmed; the branch was left untouched. Review GitHub before retrying."
            )
        return {"branch": branch, "commit_sha": commit_sha, "base_sha": revision,
                "base_branch": approved_base_branch, "base_branch_sha": approved_base_sha,
                "changed_paths": changed, "url": f"https://github.com/{REPOSITORY}/tree/{branch}",
                "default_branch": repo["default_branch"]}


def open_pull_request(issue, publication, summary=""):
    """Open/reuse a draft PR only from the exact, separately approved publication."""
    token = _saved_token()
    if not token:
        raise CodingError("Connect GitHub before opening a pull request.")
    if type(issue) is not int or not 1 <= issue <= 1_000_000:
        raise CodingError("Invalid issue number.")
    if (not isinstance(publication, dict)
            or publication.get("issue") != issue
            or not re.fullmatch(rf"agent/issue-{issue}-[a-f0-9]{{8,16}}", str(publication.get("branch", "")))
            or not re.fullmatch(r"[a-f0-9]{40,64}", str(publication.get("commit_sha", "")))
            or not re.fullmatch(r"[a-f0-9]{40,64}", str(publication.get("base_sha", "")))
            or not isinstance(publication.get("base_branch"), str)
            or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", publication.get("base_branch", ""))
            or not re.fullmatch(r"[a-f0-9]{40,64}", str(publication.get("base_branch_sha", "")))
            or publication.get("base_branch_sha") != publication.get("base_sha")
            or publication.get("source_revision") != publication.get("base_branch_sha")):
        raise CodingError("No valid approved GitHub publication is attached to this checkpoint.")
    if not re.fullmatch(r"[a-f0-9]{32}", str(publication.get("checkpoint_id", ""))):
        raise CodingError("The publication is not bound to a valid checkpoint.")
    verification = validate_verification(publication.get("verification"))
    with GitHubAPI(token) as api:
        def validate_approved_remote_identity(stage="after publication approval"):
            repo = api.repository()
            if repo["default_branch"] != publication["base_branch"]:
                raise CodingError(f"The repository default branch changed {stage}. Review the publication and approve a new base branch.")
            if api.ref(publication["base_branch"]) != publication["base_branch_sha"]:
                raise CodingError(f"The approved base branch revision changed {stage}. Review the source and approve a new publication.")
            if api.ref(publication["branch"]) != publication["commit_sha"]:
                raise CodingError(f"The published branch changed {stage}. Review its current state before opening a PR.")

        validate_approved_remote_identity()
        commit = api.commit(publication["commit_sha"])
        if not isinstance(commit, dict) or commit.get("sha") != publication["commit_sha"]:
            raise CodingError("GitHub returned a commit that does not match the published branch revision.")
        parents = commit.get("parents")
        if (not isinstance(parents, list) or len(parents) != 1
                or not isinstance(parents[0], dict)
                or parents[0].get("sha") != publication["base_sha"]):
            raise CodingError("The published commit is not based on this checkpoint's recorded source revision.")

        # The filtered lookup is repeated after an ambiguous create response,
        # so a lost HTTP response cannot lead to a duplicate PR on retry.
        owner, _name = REPOSITORY.split("/", 1)
        head_filter = quote(f"{owner}:{publication['branch']}", safe="")
        base_filter = quote(publication["base_branch"], safe="")
        lookup_path = (
            f"/repos/{REPOSITORY}/pulls?state=all&head={head_filter}"
            f"&base={base_filter}&per_page=100&page="
        )

        def confirmed_open_draft(item, *, created=False):
            """Return a result only for a fully identified, confirmed open draft PR."""
            failure_prefix = "GitHub did not confirm the new pull request" if created else "An exact matching pull request already exists"
            state = item.get("state")
            draft = item.get("draft")
            if not isinstance(state, str) or state not in {"open", "closed"}:
                raise CodingError(f"{failure_prefix} has missing or invalid state metadata. Review GitHub manually.")
            if type(draft) is not bool:
                raise CodingError(f"{failure_prefix} has missing or invalid draft metadata. Review GitHub manually.")
            if type(item.get("merged")) is not bool:
                raise CodingError(f"{failure_prefix} has missing or invalid merged metadata. Review GitHub manually.")
            if "merged_at" not in item:
                raise CodingError(f"{failure_prefix} has missing merged-at metadata. Review GitHub manually.")
            merged_at = item.get("merged_at")
            if merged_at is not None and not isinstance(merged_at, str):
                raise CodingError(f"{failure_prefix} has invalid merged-at metadata. Review GitHub manually.")
            if state != "open" or item["merged"] is True or merged_at is not None:
                if created:
                    raise CodingError("GitHub created a pull request that is not confirmed open. Review GitHub manually.")
                raise CodingError(
                    "An exact matching pull request is closed or merged. It was not reopened; review it manually."
                )
            if draft is not True:
                if created:
                    raise CodingError("GitHub created a pull request that is not a draft. It was not converted.")
                raise CodingError(
                    "An exact matching pull request is open but not a draft. It was not converted; review it manually."
                )
            number = item.get("number")
            url = item.get("html_url")
            expected_url = f"https://github.com/{REPOSITORY}/pull/{number}"
            if (type(number) is not int or not 1 <= number <= 1_000_000
                    or not isinstance(url, str) or url != expected_url):
                raise CodingError(f"{failure_prefix} has invalid number or URL metadata. Review GitHub manually.")
            return {"number": number, "url": url, "state": "open", "draft": True}

        def lookup_existing_draft_pr():
            """Return only one exact open draft; reject conflicting same-ref candidates."""
            existing = []
            for page in range(1, 21):
                page_items = api.request(
                    "GET", lookup_path + str(page), limit=1_000_000,
                )
                if not isinstance(page_items, list):
                    raise CodingError("GitHub returned an invalid pull-request lookup response.")
                if len(page_items) > 100:
                    raise CodingError("GitHub returned an oversized pull-request lookup page.")
                for item in page_items:
                    item = _require_json_object(
                        item, "GitHub returned an invalid pull-request lookup entry."
                    )
                    head = _require_json_object(
                        item.get("head"), "GitHub returned incomplete pull-request identity metadata."
                    )
                    base = _require_json_object(
                        item.get("base"), "GitHub returned incomplete pull-request identity metadata."
                    )
                    if (not _valid_git_branch_ref(head.get("ref"))
                            or not _valid_git_branch_ref(base.get("ref"))):
                        raise CodingError("GitHub returned incomplete pull-request identity metadata.")
                existing.extend(page_items)
                if len(page_items) < 100:
                    break
            else:
                raise CodingError(
                    "The matching pull-request lookup exceeded its safety limit. Review GitHub before retrying."
                )

            publication_candidates = []
            exact_matches = []
            for item in existing:
                if not isinstance(item, dict):
                    raise CodingError("GitHub returned an invalid pull-request lookup entry.")
                head = item.get("head")
                base = item.get("base")
                if not isinstance(head, dict) or not isinstance(base, dict):
                    raise CodingError("GitHub returned incomplete pull-request identity metadata.")
                # The lookup is filtered by this repository's owner/head and exact
                # base name, but still verify the complete identity from the object.
                if head.get("ref") != publication["branch"] or base.get("ref") != publication["base_branch"]:
                    continue
                head_repo = head.get("repo")
                base_repo = base.get("repo")
                if not isinstance(head_repo, dict) or not isinstance(base_repo, dict):
                    raise CodingError("GitHub returned incomplete pull-request repository metadata.")
                head_repository = head_repo.get("full_name")
                base_repository = base_repo.get("full_name")
                head_sha = head.get("sha")
                base_sha = base.get("sha")
                if (not isinstance(head_repository, str) or not isinstance(base_repository, str)
                        or not isinstance(head_sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", head_sha)
                        or not isinstance(base_sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", base_sha)):
                    raise CodingError("GitHub returned incomplete pull-request revision metadata.")
                publication_candidates.append(item)
                if (head_repository.casefold() == REPOSITORY.casefold()
                        and base_repository.casefold() == REPOSITORY.casefold()
                        and head_sha == publication["commit_sha"]
                        and base_sha == publication["base_branch_sha"]):
                    exact_matches.append(item)

            if len(publication_candidates) > 1:
                raise CodingError(
                    "Multiple pull requests already use this publication branch and base. "
                    "No PR was reused; review GitHub manually."
                )
            if not publication_candidates:
                return None
            if len(exact_matches) != 1:
                raise CodingError(
                    "A pull request already uses this publication branch and base, but its repository or revision "
                    "does not match the approved publication. No PR was reused or created; review GitHub manually."
                )
            # Closed/merged/ready-for-review PRs require a different approval.
            return confirmed_open_draft(exact_matches[0])

        def final_verified_pr(result, *, created=False):
            """Revalidate approved refs, then observe and validate this exact PR last."""
            stage = "after draft PR creation" if created else "while checking an existing PR"
            validate_approved_remote_identity(stage + ", before final pull-request state verification")
            item = api.request("GET", f"/repos/{REPOSITORY}/pulls/{result['number']}", limit=200_000)
            if not isinstance(item, dict):
                raise CodingError("GitHub returned an invalid final pull-request state response. Review GitHub manually.")
            head = item.get("head")
            base = item.get("base")
            head_repo = head.get("repo") if isinstance(head, dict) else None
            base_repo = base.get("repo") if isinstance(base, dict) else None
            if (type(item.get("number")) is not int or item["number"] != result["number"]
                    or not isinstance(head, dict) or not isinstance(base, dict)
                    or not isinstance(head_repo, dict) or not isinstance(base_repo, dict)
                    or not isinstance(head_repo.get("full_name"), str)
                    or not isinstance(base_repo.get("full_name"), str)
                    or head_repo["full_name"].casefold() != REPOSITORY.casefold()
                    or base_repo["full_name"].casefold() != REPOSITORY.casefold()
                    or head.get("ref") != publication["branch"]
                    or head.get("sha") != publication["commit_sha"]
                    or base.get("ref") != publication["base_branch"]
                    or base.get("sha") != publication["base_branch_sha"]):
                raise CodingError("The final pull-request identity no longer matches the approved publication. Review GitHub manually.")
            return confirmed_open_draft(item, created=created)

        existing_result = lookup_existing_draft_pr()
        if existing_result is not None:
            return final_verified_pr(existing_result)

        issue_data = api.issue(issue)
        verification_text = {
            "passed": "- Standard checks: PASSED (exit code 0 recorded for this checkpoint snapshot).",
            "failed": f"- Standard checks: FAILED (exit code {verification['exit_code']} recorded for this checkpoint snapshot).",
            "unavailable": "- Standard checks: UNAVAILABLE (no valid result exists in the latest checkpoint history entry).",
        }[verification["status"]]
        body = (
            f"## Summary\n\n{str(summary).strip()[:5000] or 'Implements the reviewed coding-mode patch.'}\n\n"
            f"## Verification\n\n- Source base: {publication['base_sha']}\n"
            f"- Base branch: {publication['base_branch']}\n"
            f"- Approved base revision: {publication['base_branch_sha']}\n"
            f"- Published commit: {publication['commit_sha']}\n"
            f"- Branch: {publication['branch']}\n"
            f"{verification_text}\n"
            "- CI must be rerun and the pull request reviewed before merging.\n\n"
            f"Closes #{issue}\n"
        )
        # The lookup and issue fetch above are separate network round trips.
        # Re-read the approved base and published head immediately before the
        # write so a branch advance/rename during preparation cannot retarget PR.
        validate_approved_remote_identity("before draft PR creation")
        try:
            value = api.request("POST", f"/repos/{REPOSITORY}/pulls", {
                "title": f"Fix #{issue}: {issue_data['title']}"[:250],
                "head": publication["branch"], "base": publication["base_branch"], "body": body, "draft": True,
            }, limit=200_000)
        except CodingError as create_error:
            # The request may have committed remotely even when its response was
            # lost. Recover only through the same fully paginated identity/state
            # check; never blindly replay the create request.
            try:
                recovered = lookup_existing_draft_pr()
            except CodingError:
                raise CodingError(
                    "The draft PR creation result is uncertain. Review GitHub manually before retrying."
                ) from None
            if recovered is not None:
                return final_verified_pr(recovered)
            raise create_error
        if not isinstance(value, dict):
            raise CodingError("GitHub created a pull request but returned an invalid response. Review GitHub manually.")
        response_head = value.get("head")
        response_base = value.get("base")
        if not isinstance(response_head, dict) or not isinstance(response_base, dict):
            raise CodingError("GitHub created a pull request but omitted its identity metadata. Review GitHub manually.")
        response_head_repo = response_head.get("repo")
        response_base_repo = response_base.get("repo")
        response_head_repository = response_head_repo.get("full_name") if isinstance(response_head_repo, dict) else None
        response_base_repository = response_base_repo.get("full_name") if isinstance(response_base_repo, dict) else None
        if (not isinstance(response_head_repository, str) or not isinstance(response_base_repository, str)
                or response_head_repository.casefold() != REPOSITORY.casefold()
                or response_base_repository.casefold() != REPOSITORY.casefold()
                or response_head.get("ref") != publication["branch"]
                or response_head.get("sha") != publication["commit_sha"]
                or response_base.get("ref") != publication["base_branch"]
                or response_base.get("sha") != publication["base_branch_sha"]):
            raise CodingError("GitHub created a pull request that does not match the approved publication. Review GitHub manually.")
        result = confirmed_open_draft(value, created=True)
        # The PR response describes the explicit base, while this final read
        # confirms that the approved default-branch identity and published head
        # still hold after GitHub completed the write. If they drifted, report
        # an uncertain consequential result and leave the PR for manual review.
        return final_verified_pr(result, created=True)


def _valid_git_branch_ref(value):
    """Return whether value is a well-formed short Git branch reference."""
    if not isinstance(value, str) or not value or value == "@":
        return False

    if any(
        character.isspace()
        or ord(character) < 0x20
        or ord(character) == 0x7f
        or character in "~^:?*["
        or character == "\\"
        for character in value
    ):
        return False

    if (
        value.startswith("/")
        or value.endswith("/")
        or "//" in value
        or ".." in value
        or "@{" in value
        or value.endswith(".")
    ):
        return False

    return all(
        component and not component.startswith(".") and not component.endswith(".lock")
        for component in value.split("/")
    )

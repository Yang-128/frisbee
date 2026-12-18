"""Trusted GitHub broker for the local coding workflow."""
import base64
import binascii
import hashlib
import json
import re
import uuid
from urllib.parse import quote, unquote, urlsplit
import httpx
from coding_checkpoints import validate_verification
from coding_sandbox.policy import allowed_source, MAX_FILE_BYTES, MAX_SOURCE_BYTES, MAX_FILES
from provider_keychain import KeychainError, delete_saved_credential, keychain_supported, read_saved_credential, save_saved_credential
from terminal_runner import CodingError, verified_snapshot

REPOSITORY = "Yang-128/frisbee"
API_BASE = "https://api.github.com"
MAX_TREE_ENTRIES = 8000
TOKEN_ACCOUNT = "github"


def _validated_git_object_sha(value, label):
    """Accept only full Git SHA-1/SHA-256 object IDs before URL construction."""
    if not isinstance(value, str) or not re.fullmatch(r"(?:[a-f0-9]{40}|[a-f0-9]{64})", value):
        raise CodingError(f"GitHub returned an invalid {label} object ID.")
    return value


def _git_blob_object_sha(raw, object_id):
    """Calculate the canonical Git blob object ID using its declared hash format."""
    header = b"blob " + str(len(raw)).encode("ascii") + b"\0"
    digest = hashlib.sha1 if len(object_id) == 40 else hashlib.sha256
    return digest(header + raw).hexdigest()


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
        if (not isinstance(path, str) or not path or path.startswith("//")
                or "://" in path or "\r" in path or "\n" in path
                or "\\" in path):
            raise CodingError("GitHub request path is not allowed.")
        try:
            parts = urlsplit(path)
        except ValueError:
            raise CodingError("GitHub request path is not allowed.") from None
        if parts.scheme or parts.netloc or parts.fragment:
            raise CodingError("GitHub request path is not allowed.")

        decoded_path = parts.path
        # Decode repeatedly before URL construction so raw, encoded and
        # multiply-encoded dot segments cannot be normalized by HTTPX/server.
        for _ in range(5):
            decoded = unquote(decoded_path)
            if decoded == decoded_path:
                break
            decoded_path = decoded
        else:
            raise CodingError("GitHub request path uses excessive URL encoding.")
        if decoded_path != prefix and not decoded_path.startswith(prefix + "/"):
            raise CodingError("GitHub request path is outside the fixed repository.")
        if "\\" in decoded_path or any(
            segment in {".", ".."} for segment in decoded_path.split("/")
        ):
            raise CodingError("GitHub request path contains an unsafe path segment.")

        url = httpx.URL(API_BASE + path)
        normalized_path = unquote(url.path)
        if (url.scheme != "https" or url.host != "api.github.com" or url.port not in (None, 443)
                or (normalized_path != prefix and not normalized_path.startswith(prefix + "/"))
                or "\\" in normalized_path
                or any(segment in {".", ".."} for segment in normalized_path.split("/"))):
            raise CodingError("GitHub request URL escaped the fixed repository path.")
        raw = bytearray()
        try:
            with self.client.stream(method, url, json=payload) as response:
                status = response.status_code
                if status == 401:
                    raise CodingError("GitHub rejected the token. Reconnect with a valid fine-grained token.")
                if status == 403:
                    if response.headers.get("X-RateLimit-Remaining") == "0":
                        raise CodingError("GitHub API rate limit reached. Try again after its reset.")
                    raise CodingError("GitHub denied this operation. Check repository permissions.")
                if status == 404:
                    if not_found_ok:
                        return None
                    raise CodingError("GitHub resource not found or not accessible to this token.")
                if status == 409:
                    raise CodingError("GitHub rejected the operation because repository state changed.")
                if status == 422:
                    raise CodingError("GitHub rejected the requested change. Check for a branch collision.")
                if status < 200 or status >= 300:
                    raise CodingError("GitHub request failed with HTTP " + str(status) + ".")
                for chunk in response.iter_bytes():
                    raw.extend(chunk)
                    if len(raw) > limit:
                        raise CodingError("GitHub response exceeded the size limit.")
        except CodingError:
            raise
        except httpx.RequestError:
            raise CodingError("Could not contact api.github.com. Previous state was preserved.") from None
        try:
            return httpx.Response(200, content=bytes(raw)).json()
        except (ValueError, UnicodeError):
            raise CodingError("GitHub returned invalid JSON.") from None

    def repository(self):
        value = self.request("GET", f"/repos/{REPOSITORY}", limit=500_000)
        if not isinstance(value, dict):
            raise CodingError("GitHub returned malformed repository metadata.")
        full_name = value.get("full_name")
        if not isinstance(full_name, str) or full_name.casefold() != REPOSITORY.casefold():
            raise CodingError("GitHub returned an unexpected repository.")
        private = value.get("private")
        visibility = value.get("visibility")
        expected_visibility = "private" if private is True else "public"
        if (type(private) is not bool or not isinstance(visibility, str)
                or visibility not in {"public", "private"}
                or visibility != expected_visibility):
            raise CodingError("GitHub returned missing, malformed or inconsistent repository visibility metadata.")
        branch = value.get("default_branch")
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            raise CodingError("GitHub returned an invalid default branch.")
        return {
            "full_name": full_name, "private": private, "visibility": visibility,
            "default_branch": branch, "html_url": value.get("html_url", ""),
            "permissions": value.get("permissions") if isinstance(value.get("permissions"), dict) else {},
        }

    def public_repository(self):
        """Return authenticated repository metadata only if visibility is explicitly public."""
        repo = self.repository()
        if repo["private"] is not False or repo["visibility"] != "public":
            raise CodingError("The authenticated GitHub repository is not verifiably public.")
        return repo

    def ref(self, branch):
        if not isinstance(branch, str) or not re.fullmatch(r"[A-Za-z0-9._/-]{1,200}", branch):
            raise CodingError("Invalid GitHub branch name.")
        value = self.request("GET", f"/repos/{REPOSITORY}/git/ref/heads/{quote(branch, safe='')}", limit=100_000)
        sha = (value.get("object") or {}).get("sha")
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
        if value is None:
            return None
        sha = (value.get("object") or {}).get("sha")
        if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", sha):
            raise CodingError("GitHub returned an invalid branch revision.")
        return sha

    def issue(self, number):
        if type(number) is not int or not 1 <= number <= 1_000_000:
            raise CodingError("Enter a valid GitHub issue number.")
        value = self.request("GET", f"/repos/{REPOSITORY}/issues/{number}", limit=200_000)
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
        revision = _validated_git_object_sha(revision, "commit")
        value = self.request("GET", f"/repos/{REPOSITORY}/git/commits/{revision}", limit=200_000)
        if (not isinstance(value, dict) or value.get("sha") != revision
                or not isinstance(value.get("tree"), dict)):
            raise CodingError("GitHub commit did not match the pinned source revision.")
        _validated_git_object_sha(value["tree"].get("sha"), "commit tree")
        return value

    def tree(self, tree_sha):
        tree_sha = _validated_git_object_sha(tree_sha, "tree")
        value = self.request("GET", f"/repos/{REPOSITORY}/git/trees/{tree_sha}?recursive=1")
        if not isinstance(value, dict) or value.get("sha") != tree_sha:
            raise CodingError("GitHub returned a tree with an unexpected object ID.")
        entries = value.get("tree")
        if value.get("truncated") or not isinstance(entries, list) or len(entries) > MAX_TREE_ENTRIES:
            raise CodingError("GitHub source tree is incomplete or exceeds the limit.")
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("type") not in {"blob", "tree", "commit"}:
                raise CodingError("GitHub returned a malformed source tree entry.")
            _validated_git_object_sha(entry.get("sha"), "tree entry")
        return entries

    def blob(self, sha, size):
        sha = _validated_git_object_sha(sha, "blob")
        if type(size) is not int or size < 0 or size > MAX_FILE_BYTES:
            raise CodingError("A selected GitHub source file exceeds the size limit.")
        value = self.request("GET", f"/repos/{REPOSITORY}/git/blobs/{sha}", limit=MAX_FILE_BYTES * 2)
        if not isinstance(value, dict) or value.get("sha") != sha:
            raise CodingError("GitHub returned a blob with an unexpected object ID.")
        if type(value.get("size")) is not int or value["size"] != size:
            raise CodingError("GitHub returned a source blob with an unexpected size.")
        encoded = value.get("content")
        if value.get("encoding") != "base64" or not isinstance(encoded, str):
            raise CodingError("GitHub returned an unsupported source blob.")
        # GitHub may line-wrap Base64; accept only ASCII whitespace as wrapping.
        encoded = encoded.replace("\r", "").replace("\n", "").replace(" ", "").replace("\t", "")
        try:
            raw = base64.b64decode(encoded, validate=True)
        except (ValueError, binascii.Error):
            raise CodingError("GitHub returned an invalid source blob.") from None
        if len(raw) != size or len(raw) > MAX_FILE_BYTES:
            raise CodingError("GitHub returned source blob bytes that do not match the tree size.")
        if _git_blob_object_sha(raw, sha) != sha:
            raise CodingError("GitHub source blob content does not match its Git object ID.")
        try:
            return raw.decode("utf-8")
        except UnicodeDecodeError:
            raise CodingError("A selected GitHub source file is not UTF-8 text.") from None

    def list_branches(self):
        values = self.request("GET", f"/repos/{REPOSITORY}/branches?per_page=30", limit=1_000_000)
        if not isinstance(values, list):
            raise CodingError("GitHub returned an invalid branch list.")
        return [{"name": item.get("name", ""), "sha": (item.get("commit") or {}).get("sha", "")}
                for item in values[:30]]

    def pull_request(self, number):
        if type(number) is not int or not 1 <= number <= 1_000_000:
            raise CodingError("Enter a valid pull request number.")
        value = self.request("GET", f"/repos/{REPOSITORY}/pulls/{number}", limit=200_000)
        files = self.request("GET", f"/repos/{REPOSITORY}/pulls/{number}/files?per_page=50", limit=1_000_000)
        return {
            "number": number, "title": value.get("title", ""), "body": (value.get("body") or "")[:12_000],
            "state": value.get("state", ""), "draft": bool(value.get("draft")),
            "html_url": value.get("html_url", ""), "base": (value.get("base") or {}).get("ref", ""),
            "head": (value.get("head") or {}).get("ref", ""),
            "changed_files": [{"path": item.get("filename", ""), "status": item.get("status", ""),
                               "additions": item.get("additions", 0), "deletions": item.get("deletions", 0)}
                              for item in files[:50]] if isinstance(files, list) else [],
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
        api.request("GET", f"/repos/{REPOSITORY}/contents/README.md?ref={quote(repo['default_branch'], safe='')}",
                    limit=500_000)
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
        api.request("GET", f"/repos/{REPOSITORY}/contents/README.md?ref={quote(repo['default_branch'], safe='')}",
                    limit=500_000)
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


def repository_is_public():
    """Best-effort anonymous preflight only; it never authorizes a Hydrogen dispatch."""
    try:
        response = httpx.get(
            "https://api.github.com/repos/" + REPOSITORY,
            headers={"Accept": "application/vnd.github+json"},
            timeout=15, follow_redirects=False, trust_env=False,
        )
        response.raise_for_status()
        payload = response.json()
        return (
            isinstance(payload, dict)
            and payload.get("full_name") == REPOSITORY
            and type(payload.get("private")) is bool
            and payload.get("private") is False
            and payload.get("visibility") == "public"
        )
    except Exception:
        return False


def _public_snapshot_digest(files):
    snapshot = verified_snapshot(files)
    canonical = json.dumps(
        [[path, snapshot[path]] for path in sorted(snapshot)],
        ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def make_public_source_authorization(revision, files):
    if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40,64}", revision):
        raise CodingError("The public GitHub source revision is invalid.")
    return {
        "repository": REPOSITORY,
        "revision": revision,
        "snapshot_sha256": _public_snapshot_digest(files),
    }


def verify_public_source_authorization(authorization, revision, files, *, verify_host=False):
    """Validate the approved snapshot and optionally re-read authenticated host state."""
    if (not isinstance(authorization, dict)
            or set(authorization) != {"repository", "revision", "snapshot_sha256"}
            or authorization.get("repository") != REPOSITORY
            or authorization.get("revision") != revision
            or not isinstance(authorization.get("snapshot_sha256"), str)
            or not re.fullmatch(r"[a-f0-9]{64}", authorization["snapshot_sha256"])):
        raise CodingError("The approved public GitHub source authorization is missing or malformed.")
    if _public_snapshot_digest(files) != authorization["snapshot_sha256"]:
        raise CodingError("The approved public GitHub source snapshot changed after authorization.")
    if verify_host:
        token = _saved_token()
        if not token:
            raise CodingError("GitHub authentication is unavailable; current public visibility cannot be verified.")
        with GitHubAPI(token) as api:
            repository = api.public_repository()
            if repository.get("full_name", "").casefold() != REPOSITORY.casefold():
                raise CodingError("The authenticated GitHub repository is no longer verifiably public.")
            pinned_commit = api.commit(revision)
            if pinned_commit.get("sha") != revision:
                raise CodingError("GitHub did not confirm the exact authorized source commit.")
    return True


def remote_source(revision=None, *, api=None, require_public=False):
    """Read allowlisted UTF-8 blobs at one exact remote commit SHA."""
    token = _saved_token()
    if not token and api is None:
        raise CodingError("Connect GitHub before retrieving a remote source snapshot.")
    owner_api = api or GitHubAPI(token)
    close_api = api is None
    try:
        repo = owner_api.public_repository() if require_public else owner_api.repository()
        if revision is None:
            revision = owner_api.ref(repo["default_branch"])
        commit = owner_api.commit(revision)
        if commit.get("sha") != revision:
            raise CodingError("GitHub did not confirm the exact source commit.")
        files, total = {}, 0
        for entry in owner_api.tree(commit["tree"]["sha"]):
            path = entry.get("path")
            if not allowed_source(path):
                continue
            if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                raise CodingError("GitHub source contains a selected symlink or unsupported object.")
            content = owner_api.blob(entry.get("sha"), entry.get("size"))
            total += len(content.encode("utf-8"))
            if total > MAX_SOURCE_BYTES or len(files) >= MAX_FILES:
                raise CodingError("GitHub source snapshot exceeds the coding workspace limit.")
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
        base_unselected_objects = {}
        base_entries = api.tree(commit["tree"]["sha"])
        for entry in base_entries:
            path = entry.get("path")
            if not isinstance(path, str):
                raise CodingError("The pinned source tree contains an invalid path.")
            if allowed_source(path):
                if entry.get("type") != "blob" or entry.get("mode") not in {"100644", "100755"}:
                    raise CodingError("The pinned source contains an unsupported selected object.")
                original[path] = api.blob(entry.get("sha"), entry.get("size"))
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
                path = entry.get("path")
                if not isinstance(path, str):
                    raise CodingError("The deterministic publication branch contains an invalid tree path.")
                if entry.get("type") == "tree":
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
            blob = api.request("POST", f"/repos/{REPOSITORY}/git/blobs", {
                "content": base64.b64encode(after[path].encode("utf-8")).decode("ascii"),
                "encoding": "base64",
            }, limit=100_000)
            sha = blob.get("sha")
            if not isinstance(sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", sha):
                raise CodingError("GitHub did not create a valid source blob.")
            tree.append({"path": path, "mode": modes.get(path, "100644"), "type": "blob", "sha": sha})
        new_tree = api.request("POST", f"/repos/{REPOSITORY}/git/trees",
                               {"base_tree": commit["tree"]["sha"], "tree": tree}, limit=200_000)
        tree_sha = new_tree.get("sha")
        if not isinstance(tree_sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", tree_sha):
            raise CodingError("GitHub did not create a valid source tree.")
        new_commit = api.request("POST", f"/repos/{REPOSITORY}/git/commits", {
            "message": f"coding: implement issue #{issue}", "tree": tree_sha, "parents": [revision],
        }, limit=200_000)
        commit_sha = new_commit.get("sha")
        if not isinstance(commit_sha, str) or not re.fullmatch(r"[a-f0-9]{40,64}", commit_sha):
            raise CodingError("GitHub did not create a valid commit.")

        # Blob/tree/commit creation writes only unreferenced Git objects. The
        # branch ref is the first visible publication effect, so repeat the
        # complete base-identity read at the last possible point before it.
        validate_approved_base("during publication object preparation")
        try:
            api.request("POST", f"/repos/{REPOSITORY}/git/refs", {
                "ref": "refs/heads/" + branch, "sha": commit_sha,
            }, limit=100_000)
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

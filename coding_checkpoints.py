"""Private, bounded local source checkpoints. Never apply a model-generated patch on the host."""
import json
import os
import re
import tempfile
from pathlib import Path

from terminal_runner import CodingError, verified_snapshot

MAX_BYTES = 40_000_000
MAX_SAVED = 12


def verification_from_checks(checks):
    """Return a strict, three-state interpretation of one snapshot's checks."""
    if not isinstance(checks, dict):
        return {"status": "unavailable", "exit_code": None}
    exit_code = checks.get("exit_code")
    # bool is an int subclass in Python; it is not a valid process exit code.
    if type(exit_code) is not int:
        return {"status": "unavailable", "exit_code": None}
    return {"status": "passed" if exit_code == 0 else "failed",
            "exit_code": exit_code}


def latest_verification(history):
    """Interpret only the latest history entry; never borrow checks from an older snapshot."""
    latest = history[-1] if isinstance(history, list) and history else None
    checks = latest.get("checks") if isinstance(latest, dict) else None
    return verification_from_checks(checks)


def validate_verification(value):
    """Validate a server-created publication verification record."""
    if not isinstance(value, dict) or set(value) != {"status", "exit_code"}:
        raise CodingError("Publication verification metadata is invalid.")
    if not isinstance(value.get("status"), str):
        raise CodingError("Publication verification status is invalid.")
    normalized = verification_from_checks({"exit_code": value.get("exit_code")})
    if normalized != value:
        raise CodingError("Publication verification metadata is inconsistent.")
    if value.get("status") not in {"passed", "failed", "unavailable"}:
        raise CodingError("Publication verification status is invalid.")
    return normalized


class CheckpointStore:
    def __init__(self, directory=None):
        if directory is None:
            directory = Path.home() / ".my-ai-agent" / "coding-checkpoints"
        self.directory = Path(directory)

    def prepare(self):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.directory.is_symlink() or not self.directory.is_dir():
            raise CodingError("Invalid coding checkpoint directory.")
        if self.directory.stat().st_uid != os.getuid():
            raise CodingError("Coding checkpoint directory owner mismatch.")
        os.chmod(self.directory, 0o700)

    def path(self, identifier):
        if not isinstance(identifier, str) or not re.fullmatch(r"[a-f0-9]{32}", identifier):
            raise CodingError("Invalid checkpoint identifier.")
        return self.directory / (identifier + ".json")

    def read(self, identifier):
        self.prepare()
        path = self.path(identifier)
        try:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
                if os.fstat(stream.fileno()).st_uid != os.getuid():
                    raise CodingError("Checkpoint owner mismatch.")
                raw = stream.read(MAX_BYTES + 1)
        except OSError as exc:
            raise CodingError("Checkpoint unavailable.") from exc
        if len(raw) > MAX_BYTES:
            raise CodingError("Checkpoint exceeds the size limit.")
        try:
            record = json.loads(raw)
            if (record["id"] != identifier or type(record["issue"]) is not int
                    or not re.fullmatch(r"[a-f0-9]{40,64}", record["revision"])
                    or not isinstance(record["history"], list) or len(record["history"]) > 12
                    or any(not isinstance(item, dict) for item in record["history"])):
                raise ValueError("Invalid checkpoint metadata")
            verified_snapshot(record["files"])
        except (ValueError, TypeError, KeyError) as exc:
            raise CodingError("Invalid checkpoint data.") from exc
        return record

    def save(self, identifier, issue, revision, files, history):
        self.prepare()
        path = self.path(identifier)
        if not path.exists() and len(list(self.directory.glob("*.json"))) >= MAX_SAVED:
            raise CodingError("Checkpoint capacity reached; review and delete an old checkpoint first.")
        record = {"id": identifier, "issue": issue, "revision": revision,
                  "files": verified_snapshot(files), "history": history[-12:]}
        raw = json.dumps(record, ensure_ascii=False).encode("utf-8")
        if len(raw) > MAX_BYTES:
            raise CodingError("Checkpoint exceeds the size limit.")
        fd, name = tempfile.mkstemp(prefix=".checkpoint-", dir=self.directory)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, path)
        finally:
            if os.path.exists(name):
                os.unlink(name)

    def list(self):
        self.prepare()
        result = []
        for path in sorted(self.directory.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:MAX_SAVED]:
            try:
                record = self.read(path.stem)
            except CodingError:
                continue
            last = record["history"][-1] if record["history"] else {}
            verification = latest_verification(record["history"])
            roadmap = next((item["issue_progress"] for item in reversed(record["history"])
                            if isinstance(item.get("issue_progress"), dict)), None)
            result.append({"id": record["id"], "issue": record["issue"], "revision": record["revision"],
                           "last_model": last.get("model"), "last_reason": last.get("reason"),
                           "issue_progress": roadmap, "verification": verification,
                           "verification_status": verification["status"],
                           "checks_passed": verification["status"] == "passed"})
        return result

    def delete(self, identifier):
        self.prepare()
        path = self.path(identifier)
        if path.is_symlink():
            raise CodingError("Invalid checkpoint path.")
        path.unlink(missing_ok=True)

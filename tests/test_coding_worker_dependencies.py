"""Regression tests for the production Coding worker dependency lock."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from scripts import verify_coding_worker_lock as verifier


class CodingWorkerDependencyLockTests(unittest.TestCase):
    def write(self, root, name, content):
        path = root / name
        path.write_text(content, encoding="utf-8")
        return path

    def test_lock_entries_require_exact_versions_and_sha256_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            digest = "a" * 64
            valid = self.write(
                root, "valid.lock",
                f"commonmark==0.9.1 --hash=sha256:{digest}\n",
            )
            entries = verifier.parse_lock(valid)
            self.assertEqual(entries["commonmark"][0], "0.9.1")
            self.assertEqual(entries["commonmark"][1], {digest})

            unhashed = self.write(root, "unhashed.lock", "commonmark==0.9.1\n")
            with self.assertRaisesRegex(ValueError, "no SHA-256 hashes"):
                verifier.parse_lock(unhashed)

            unpinned = self.write(root, "unpinned.lock", "commonmark>=0.9\n")
            with self.assertRaisesRegex(ValueError, "unsupported or unpinned"):
                verifier.parse_lock(unpinned)

    def test_source_manifest_versions_must_match_lock_across_includes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            digest = "b" * 64
            self.write(root, "requirements.txt", (
                "fastapi==0.162.7\n"
                'keyring==25.7.0; sys_platform == "darwin"\n'
            ))
            manifest = self.write(root, "requirements-test.txt", (
                "-r requirements.txt\n"
                "commonmark==0.9.1\n"
            ))
            entries = {
                "fastapi": ("0.162.7", {digest}),
                "commonmark": ("0.9.1", {digest}),
                "transitive-dependency": ("1.4.2", {digest}),
            }
            roots = verifier.verify_manifest_coverage(manifest, entries)
            self.assertEqual(roots, {"fastapi": "0.162.7", "commonmark": "0.9.1"})

            entries["fastapi"] = ("0.162.6", {digest})
            with self.assertRaisesRegex(ValueError, "locked versions differ"):
                verifier.verify_manifest_coverage(manifest, entries)

    def test_conflicting_or_unpinned_direct_inputs_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            conflicting = self.write(
                root, "requirements.txt",
                "fastapi==0.162.7\nfastapi==0.162.6\n",
            )
            with self.assertRaisesRegex(ValueError, "conflicting direct worker pins"):
                verifier.manifest_roots(conflicting)

            unpinned = self.write(root, "unpinned.txt", "fastapi>=0.162\n")
            with self.assertRaisesRegex(ValueError, "direct worker dependency must be pinned"):
                verifier.manifest_roots(unpinned)

    def test_installed_inventory_must_match_every_application_package(self):
        digest = "c" * 64
        entries = {"commonmark": ("0.9.1", {digest})}
        commonmark = SimpleNamespace(metadata={"Name": "commonmark"}, version="0.9.1")
        bootstrap = SimpleNamespace(metadata={"Name": "pip"}, version="25.0")
        with patch.object(
            verifier.importlib.metadata, "distributions", return_value=[commonmark, bootstrap],
        ):
            verifier.verify_installed(entries)
        extra = SimpleNamespace(metadata={"Name": "unexpected"}, version="1.0")
        with patch.object(
            verifier.importlib.metadata, "distributions", return_value=[commonmark, bootstrap, extra],
        ):
            with self.assertRaisesRegex(ValueError, "extra"):
                verifier.verify_installed(entries)


if __name__ == "__main__":
    unittest.main()

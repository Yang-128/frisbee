"""Regression tests for complete and repeatable generated repository indexes."""
import re
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from scripts import generate_code_map


ROOT = Path(__file__).resolve().parents[1]
GENERATED_DOCS = (
    "REPOSITORY_MAP.md",
    "DEPENDENCY_MAP.md",
    "FUNCTION_INDEX.md",
    "FEATURE_CODE_MAP.md",
)


class RepositoryIndexGenerationTests(unittest.TestCase):
    def test_git_output_enumerates_safe_source_snapshot_without_git_metadata(self):
        with tempfile.TemporaryDirectory() as directory, tempfile.TemporaryDirectory() as external_directory:
            root = Path(directory)
            external = Path(external_directory)
            (root / "src").mkdir()
            (root / "docs").mkdir()
            (root / "node_modules").mkdir()
            (root / "src" / "main.py").write_text("value = 1\n", encoding="utf-8")
            (root / "docs" / "guide.md").write_text("guide\n", encoding="utf-8")
            (root / ".env").write_text("TOKEN=not-for-index\n", encoding="utf-8")
            (root / "api_debug.log").write_text("runtime diagnostic data\n", encoding="utf-8")
            (root / "node_modules" / "library.js").write_text("secret\n", encoding="utf-8")
            (external / "only-via-directory-link.py").write_text("secret = True\n", encoding="utf-8")
            (root / "src" / "file-link.py").symlink_to(root / "src" / "main.py")
            (root / "src" / "directory-link").symlink_to(external, target_is_directory=True)

            self.assertFalse((root / ".git").exists(), "The fixture must not contain Git metadata.")
            with patch.object(generate_code_map, "ROOT", root):
                original_is_file = Path.is_file
                with patch.object(
                    Path,
                    "is_file",
                    new=lambda candidate: (
                        self.assertFalse(
                            candidate.is_symlink(),
                            "The no-Git inventory must not stat through symlinks.",
                        )
                        or original_is_file(candidate)
                    ),
                ):
                    inventoried = generate_code_map.git_output("ls-files")
                    self.assertEqual(inventoried, ["docs/guide.md", "src/main.py"])
                    self.assertEqual(generate_code_map.git_output("status", "--short"), [])
                self.assertNotIn("src/file-link.py", inventoried)
                self.assertNotIn("src/directory-link", inventoried)
                self.assertNotIn("src/directory-link/only-via-directory-link.py", inventoried)
                self.assertNotIn(".env", inventoried)
                self.assertNotIn("api_debug.log", inventoried)
                self.assertNotIn("node_modules/library.js", inventoried)

    def test_python_test_method_is_attributed_to_its_actual_class(self):
        symbols = generate_code_map.python_symbols(
            ROOT / "tests" / "test_project_memory_ui.py"
        )
        names = {name for _, kind, name in symbols if kind in {"function", "async function"}}
        expected = (
            "CodingMemoryOptInTests."
            "test_coding_mode_memory_is_default_off_forwarded_and_consumed_once"
        )
        self.assertIn(expected, names)
        self.assertNotIn(
            "ProjectMemoryComposerTests."
            "test_coding_mode_memory_is_default_off_forwarded_and_consumed_once",
            names,
        )

    def test_generation_indexes_every_eligible_tracked_file_and_is_repeatable(self):
        generate_code_map.main()

        expected_tracked = {
            name for name in generate_code_map.git_output("ls-files")
            if generate_code_map.safe_path(name) and (ROOT / name).is_file()
        }
        repository_map = (ROOT / "docs" / "REPOSITORY_MAP.md").read_text(encoding="utf-8")
        indexed_paths = {
            line.split("|")[1].strip().strip(chr(96))
            for line in repository_map.splitlines()
            if line.startswith("|") and len(line.split("|")) > 2
        }
        self.assertTrue(expected_tracked.issubset(indexed_paths))
        generic_purpose = re.compile(
            r"^(?:Repository support asset at .+|"
            r"(?:Python module|JavaScript application script|HTML application page|"
            r"Application stylesheet|Rust desktop application source|"
            r"TOML package or build configuration|JSON application or tooling configuration|"
            r"YAML workflow configuration|YAML configuration|Project documentation|"
            r"Application image asset|macOS application icon asset|"
            r"Web application manifest) for [^.]+)\.$"
        )
        for name in expected_tracked:
            with self.subTest(path=name):
                purpose = generate_code_map.file_purpose(name)
                self.assertTrue(purpose.strip())
                self.assertIsNone(
                    generic_purpose.fullmatch(purpose),
                    f"{name} has a generic or path-only purpose: {purpose}",
                )

        expected_purposes = {
            "coding_sandbox/Dockerfile": (
                "Builds the isolated coding workspace image from immutable multi-platform Node.js and Python "
                "OCI digests and a hash-verified Python dependency lock."
            ),
            "coding_sandbox/policy.py": (
                "Defines the coding workspace source allowlist, path-safety checks, and per-file "
                "and aggregate source limits."
            ),
            "coding_sandbox/worker.py": (
                "Implements trusted in-container file listing, reading, searching, snapshotting, "
                "and bounded edits for the isolated coding workspace."
            ),
            "scripts/start-coding.sh": (
                "Starts the separate loopback-only Coding Mode listener on port 8001 and issues "
                "a per-session token without restarting the main application."
            ),
        }
        for name, expected_purpose in expected_purposes.items():
            with self.subTest(specific_purpose=name):
                self.assertEqual(generate_code_map.file_purpose(name), expected_purpose)

        dependency_map = (ROOT / "docs" / "DEPENDENCY_MAP.md").read_text(encoding="utf-8")
        for name in (
            "coding_agent.py",
            "coding_routes.py",
            "coding_chain.py",
            "tests/test_workplace_memory_security.py",
        ):
            with self.subTest(dependency=name):
                self.assertIn(f"### {chr(96)}{name}{chr(96)}", dependency_map)

        function_index = (ROOT / "docs" / "FUNCTION_INDEX.md").read_text(encoding="utf-8")
        self.assertIn(f"### {chr(96)}coding_chain.py{chr(96)}", function_index)
        self.assertIn(
            "CodingMemoryOptInTests.test_coding_mode_memory_is_default_off_forwarded_and_consumed_once",
            function_index,
        )
        self.assertNotIn(
            "ProjectMemoryComposerTests.test_coding_mode_memory_is_default_off_forwarded_and_consumed_once",
            function_index,
        )

        feature_map = (ROOT / "docs" / "FEATURE_CODE_MAP.md").read_text(encoding="utf-8")
        self.assertIn("## Project-scoped workplace memory", feature_map)
        self.assertIn(f"{chr(96)}tests/test_workplace_memory_security.py{chr(96)}", feature_map)

        first_pass = {
            name: (ROOT / "docs" / name).read_text(encoding="utf-8")
            for name in GENERATED_DOCS
        }
        generate_code_map.main()
        second_pass = {
            name: (ROOT / "docs" / name).read_text(encoding="utf-8")
            for name in GENERATED_DOCS
        }
        self.assertEqual(first_pass, second_pass)


if __name__ == "__main__":
    unittest.main()

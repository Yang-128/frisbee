"""Compile production worker dependencies into a hash-locked manifest.

Requires pip-tools==7.7.0 in the invoking Python 3.12 environment.
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    subprocess.run([
        sys.executable, "-m", "piptools", "compile", "--resolver=backtracking",
        "--generate-hashes", "--allow-unsafe", "--strip-extras",
        "--output-file", str(ROOT / "requirements-coding-worker.lock"),
        "requirements-test.txt",
    ], cwd=ROOT, check=True)


if __name__ == "__main__":
    main()

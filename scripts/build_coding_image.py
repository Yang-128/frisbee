"""Build the immutable, hash-locked Coding worker image for a selected platform."""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SUPPORTED_PLATFORMS = ("linux/amd64", "linux/arm64")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--platform", choices=SUPPORTED_PLATFORMS,
                        help="Explicit Buildx target; omit to use the Docker host platform.")
    args = parser.parse_args()
    subprocess.run([sys.executable, str(ROOT / "scripts" / "verify_coding_image_inputs.py")],
                   cwd=ROOT, check=True)
    with tempfile.TemporaryDirectory(prefix="agent-coding-build-") as temp:
        dest = Path(temp)
        for name in ("Dockerfile", "policy.py", "worker.py"):
            shutil.copyfile(ROOT / "coding_sandbox" / name, dest / name)
        for name in ("requirements.txt", "requirements-test.txt", "requirements-coding-worker.lock"):
            shutil.copyfile(ROOT / name, dest / name)
        (dest / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts" / "verify_coding_worker_lock.py",
                        dest / "scripts" / "verify_coding_worker_lock.py")
        subprocess.run([sys.executable, str(ROOT / "scripts" / "verify_coding_worker_lock.py"),
                        "--manifest", str(dest / "requirements-test.txt"),
                        "--lock", str(dest / "requirements-coding-worker.lock")],
                       cwd=ROOT, check=True)
        command = ["docker", "buildx", "build", "--load", "-t", "my-ai-agent-coding:local"]
        if args.platform:
            command.extend(["--platform", args.platform])
        command.append(str(dest))
        subprocess.run(command, check=True)


if __name__ == "__main__":
    main()

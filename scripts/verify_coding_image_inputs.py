"""Verify pinned multi-platform OCI indexes and Dockerfile references."""
import json
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "node:22-bookworm": "sha256:9e8b1147e80ab337b0f2f41bfac690fea276ca07260da6131096cee403152d63",
    "python:3.12-bookworm": "sha256:bbd44eaa651f18cc0807e7bc5f758bbfc87470bf3e27dd6e471022a9b325dd9d",
}
REQUIRED = {("linux", "amd64"), ("linux", "arm64")}


def main():
    dockerfile = (ROOT / "coding_sandbox" / "Dockerfile").read_text(encoding="utf-8")
    found = {}
    for line in dockerfile.splitlines():
        if not line.lstrip().upper().startswith("FROM "):
            continue
        match = re.match(r"^FROM\s+--platform=\$TARGETPLATFORM\s+([^\s]+)", line.strip())
        if not match:
            raise SystemExit(f"mutable or implicit platform base image reference: {line}")
        reference = match.group(1)
        name, separator, digest = reference.partition("@")
        if not separator or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise SystemExit(f"base image lacks immutable SHA-256 digest: {reference}")
        if name not in EXPECTED or EXPECTED[name] != digest or name in found:
            raise SystemExit(f"unreviewed or duplicate base image reference: {reference}")
        found[name] = digest
    if found != EXPECTED:
        raise SystemExit(f"unexpected base image set: {found}")
    for name, digest in EXPECTED.items():
        reference = f"docker.io/library/{name}@{digest}"
        result = subprocess.run(["docker", "buildx", "imagetools", "inspect", "--raw", reference],
                                check=True, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        manifests = json.loads(result.stdout).get("manifests", [])
        platforms = {(m.get("platform", {}).get("os"), m.get("platform", {}).get("architecture"))
                     for m in manifests}
        missing = REQUIRED - platforms
        if missing:
            raise SystemExit(f"{reference} lacks required platforms: {sorted(missing)}")
        print(f"PASS: {reference} supports linux/amd64 and linux/arm64")
    print("PASS: immutable base-image references and target-platform selection")


if __name__ == "__main__":
    main()

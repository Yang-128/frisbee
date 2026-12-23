"""Verify the worker dependency lock and the installed image package inventory."""
import argparse
import importlib.metadata
import re
from pathlib import Path

PACKAGE_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(?:\[[^]]+\])?==([^;\s]+)")
HASH = re.compile(r"--hash=sha256:([0-9a-f]{64})")
BOOTSTRAP = {"pip", "setuptools", "wheel"}


def canonical(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_lock(path):
    entries, current = {}, None

    def finish():
        if current is not None:
            name, version, hashes = current
            if not hashes:
                raise ValueError(f"{name}=={version} has no SHA-256 hashes")
            entries[name] = (version, hashes)

    for number, raw in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        match = PACKAGE_LINE.match(line)
        if match:
            finish()
            name = canonical(match.group(1))
            if name in entries:
                raise ValueError(f"duplicate lock entry for {name} at line {number}")
            current = [name, match.group(2), set(HASH.findall(line))]
        elif HASH.findall(line) and current is not None:
            current[2].update(HASH.findall(line))
        else:
            raise ValueError(f"unsupported or unpinned lock syntax at line {number}: {line}")
    finish()
    if not entries:
        raise ValueError("empty worker lock")
    return entries


def manifest_roots(path, seen=None):
    path = Path(path).resolve()
    seen = set() if seen is None else seen
    if path in seen:
        return {}
    seen.add(path)
    roots = {}

    def add(name, version, source):
        previous = roots.get(name)
        if previous is not None and previous != version:
            raise ValueError(
                f"conflicting direct worker pins for {name}: {previous} and {version} ({source})"
            )
        roots[name] = version

    for number, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith(("-r ", "--requirement ")):
            nested = manifest_roots(path.parent / line.split(maxsplit=1)[1], seen)
            for name, version in nested.items():
                add(name, version, f"{path}:{number}")
            continue
        if line.startswith("-"):
            raise ValueError(f"unsupported dependency option in {path}:{number}: {line}")
        parts = line.split(";", 1)
        requirement, marker = parts[0].strip(), parts[1].strip() if len(parts) == 2 else ""
        if "sys_platform" in marker and "darwin" in marker:
            continue
        match = PACKAGE_LINE.match(requirement)
        if not match:
            raise ValueError(f"direct worker dependency must be pinned: {path}:{number}: {line}")
        add(canonical(match.group(1)), match.group(2), f"{path}:{number}")
    return roots


def verify_manifest_coverage(manifest, entries):
    """Require every active direct input to have the exact version selected in the lock."""
    roots = manifest_roots(manifest)
    missing = set(roots) - set(entries)
    if missing:
        raise ValueError(f"direct dependencies missing from lock: {sorted(missing)}")
    mismatched = {
        name: (source_version, entries[name][0])
        for name, source_version in roots.items()
        if entries[name][0] != source_version
    }
    if mismatched:
        raise ValueError(f"locked versions differ from direct worker inputs: {mismatched}")
    return roots


def verify_installed(entries):
    installed = {}
    for dist in importlib.metadata.distributions():
        name = dist.metadata.get("Name")
        if name:
            installed[canonical(name)] = dist.version
    expected, actual = set(entries), set(installed) - BOOTSTRAP
    missing, extra = expected - set(installed), actual - expected
    wrong = {n: (entries[n][0], installed.get(n)) for n in expected & set(installed)
             if entries[n][0] != installed[n]}
    if missing or extra or wrong:
        raise ValueError(f"installed package inventory differs: missing={sorted(missing)}, "
                         f"extra={sorted(extra)}, versions={wrong}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True)
    parser.add_argument("--lock", required=True)
    parser.add_argument("--check-installed", action="store_true")
    args = parser.parse_args()
    entries = parse_lock(args.lock)
    try:
        roots = verify_manifest_coverage(args.manifest, entries)
    except ValueError as error:
        raise SystemExit(str(error)) from error
    if "commonmark" not in entries:
        raise SystemExit("commonmark must remain in the production worker lock")
    if args.check_installed:
        verify_installed(entries)
    print(f"PASS: {len(entries)} pinned packages with SHA-256 hashes; {len(roots)} active Linux roots covered"
          + ("; installed inventory matches" if args.check_installed else ""))


if __name__ == "__main__":
    main()

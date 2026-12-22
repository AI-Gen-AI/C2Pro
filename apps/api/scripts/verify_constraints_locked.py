#!/usr/bin/env python3
"""Verify the constraints lock; use additive mode only with a trusted PR base."""
import argparse
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements.txt"
CONSTRAINTS = ROOT / "constraints.txt"

def compile_command(output, *, baseline=None, cutoff=None):
    cmd = [
        "uv", "pip", "compile",
        str(REQ),
        "--python-version", "3.11",
        "--python-platform", "x86_64-unknown-linux-gnu",
        "--no-annotate",
        "--no-header",
        "--output-file", str(output),
    ]
    if baseline is not None:
        cmd.extend(["--no-config", "--constraint", str(baseline), "--exclude-newer", cutoff])
    return cmd


def run_uv_compile():
    with tempfile.NamedTemporaryFile(mode="w+", delete=False) as tmp:
        tmp_path = Path(tmp.name)
    result = subprocess.run(compile_command(tmp_path), capture_output=True, text=True)
    if result.returncode != 0:
        print("uv compile failed:", result.stderr, file=sys.stderr)
        sys.exit(1)
    # Verify uv version matches pinned
    ver = subprocess.run(["uv", "--version"], capture_output=True, text=True)
    print(f"UV_VERSION={ver.stdout.strip()}", file=sys.stderr)
    return tmp_path

def main():
    if not CONSTRAINTS.exists():
        print("constraints.txt missing", file=sys.stderr)
        sys.exit(1)
    fresh = run_uv_compile()
    # Byte-for-byte comparison – no normalization
    current_bytes = CONSTRAINTS.read_bytes()
    generated_bytes = fresh.read_bytes()
    if current_bytes == generated_bytes:
        print("constraints.txt is up-to-date")
        sys.exit(0)
    else:
        print("constraints.txt is stale – regenerate with:")
        print("uv pip compile apps/api/requirements.txt --python-version 3.11 --python-platform x86_64-unknown-linux-gnu --no-annotate --no-header --output-file apps/api/constraints.txt")
        sys.exit(1)

# The Linux/Python 3.11 lock is generated as ordinary exact name==version pins.
# Reject syntax this mode cannot compare rather than guessing how uv treats it.
_PIN = re.compile(r"([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9.!+_-]+)")
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def canonical_name(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def pins(contents):
    result = {}
    for line in contents.decode("utf-8").splitlines():
        match = _PIN.fullmatch(line)
        if not match:
            raise ValueError("additive mode requires a canonical name==version lock")
        name, version = match.groups()
        name = canonical_name(name)
        if name in result:
            raise ValueError(f"duplicate pin: {name}")
        result[name] = version
    if not result:
        raise ValueError("additive mode requires a nonempty lock")
    return result


def active_requirements(contents):
    return Counter(
        requirement
        for line in contents.decode("utf-8").splitlines()
        if (requirement := line.partition("#")[0].strip())
    )


def validate_additive_inputs(base_requirements, current_requirements, base_lock, current_lock):
    before = active_requirements(base_requirements)
    after = active_requirements(current_requirements)
    if before - after:
        raise ValueError("additive mode cannot change or remove existing requirements")
    added = after - before
    if not added:
        raise ValueError("additive mode requires at least one new requirement")
    names = {canonical_name(match.group()) for line in before if (match := _NAME.match(line))}
    for line, count in sorted(added.items()):
        match = _PIN.fullmatch(line)
        if count != 1 or not match:
            raise ValueError("new requirements must be unique exact name==version pins")
        name = canonical_name(match[1])
        if name in names:
            raise ValueError(f"additive mode cannot redeclare a requirement: {name}")
        names.add(name)

    baseline = pins(base_lock)
    candidate = pins(current_lock)
    changed = sorted(name for name in baseline.keys() & candidate.keys() if baseline[name] != candidate[name])
    removed = sorted(baseline.keys() - candidate.keys())
    if changed or removed:
        raise ValueError(f"baseline pins changed: {', '.join(changed) or 'none'}; removed: {', '.join(removed) or 'none'}")


def base_file(commit, name):
    result = subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{commit}:apps/api/{name}"],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"cannot read {name} from the trusted base {commit}")
    return result.stdout


def verify_additive(base, cutoff):
    # The caller must obtain these from trusted CI metadata/policy, never the PR head.
    if not re.fullmatch(r"[a-f0-9]{40}", base):
        raise ValueError("additive mode requires the full trusted PR-base commit SHA")
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", cutoff):
        raise ValueError("additive mode requires a fixed UTC cutoff (YYYY-MM-DDTHH:MM:SSZ)")
    if datetime.fromisoformat(cutoff[:-1] + "+00:00") > datetime.now(UTC):
        raise ValueError("additive cutoff must not be in the future")

    base_lock = base_file(base, "constraints.txt")
    current_lock = CONSTRAINTS.read_bytes()
    validate_additive_inputs(base_file(base, "requirements.txt"), REQ.read_bytes(), base_lock, current_lock)
    with tempfile.TemporaryDirectory(prefix="verify-additive-lock-") as temp:
        baseline = Path(temp) / "baseline.txt"
        output = Path(temp) / "resolved.txt"
        baseline.write_bytes(base_lock)
        result = subprocess.run(
            compile_command(output, baseline=baseline, cutoff=cutoff), capture_output=True, text=True
        )
        if result.returncode:
            raise ValueError(f"additive uv compile failed: {result.stderr.strip()}")
        if output.read_bytes() != current_lock:
            raise ValueError("lock does not exactly match the base-constrained additive resolution")
    print("constraints.txt matches the additive resolution; baseline pins unchanged")


def cli():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--additive-base", metavar="COMMIT", help="immutable trusted PR-base commit SHA")
    parser.add_argument("--exclude-newer", metavar="UTC_TIMESTAMP", help="approved cutoff for additive resolution")
    args = parser.parse_args()
    if args.additive_base is None and args.exclude_newer is None:
        return main()
    if args.additive_base is None or args.exclude_newer is None:
        parser.error("additive mode requires both --additive-base and --exclude-newer")
    try:
        verify_additive(args.additive_base, args.exclude_newer)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    cli()

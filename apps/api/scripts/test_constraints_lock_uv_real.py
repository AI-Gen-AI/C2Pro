#!/usr/bin/env python3
"""Exercise verify_constraints_locked.py against the real, pinned uv resolver."""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

EXPECTED_UV_VERSION = "uv 0.12.19"
SCRIPT = Path(__file__).resolve().parent / "verify_constraints_locked.py"
COMPILE_FLAGS = [
    "--python-version",
    "3.11",
    "--python-platform",
    "x86_64-unknown-linux-gnu",
    "--no-annotate",
    "--no-header",
]


def checked_uv_version() -> str:
    result = subprocess.run(["uv", "--version"], check=True, capture_output=True, text=True)
    version = result.stdout.strip()
    if not version.startswith(EXPECTED_UV_VERSION):
        raise AssertionError(f"expected {EXPECTED_UV_VERSION}, got {version}")
    return version


def compile_seed(requirements: Path, constraints: Path) -> None:
    result = subprocess.run(
        ["uv", "pip", "compile", str(requirements), *COMPILE_FLAGS, "--output-file", str(constraints)],
        capture_output=True,
        text=True,
        timeout=180,
    )
    if result.returncode:
        raise AssertionError(f"uv seed resolution failed ({result.returncode}):\n{result.stderr}")


def verify(requirements_text: str, constraints_text: str) -> subprocess.CompletedProcess[str]:
    with tempfile.TemporaryDirectory(prefix="c2pro-real-uv-lock-") as temp_dir:
        api_dir = Path(temp_dir) / "apps" / "api"
        scripts_dir = api_dir / "scripts"
        scripts_dir.mkdir(parents=True)
        shutil.copy2(SCRIPT, scripts_dir / SCRIPT.name)
        requirements = api_dir / "requirements.txt"
        constraints = api_dir / "constraints.txt"
        requirements.write_text(requirements_text, encoding="utf-8")
        constraints.write_text(constraints_text, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, str(scripts_dir / SCRIPT.name)],
            cwd=api_dir,
            capture_output=True,
            text=True,
            timeout=180,
        )
        result.seed_constraints = constraints_text
        return result


def assert_success(result: subprocess.CompletedProcess[str], case: str) -> None:
    if result.returncode != 0 or "constraints.txt is up-to-date" not in result.stdout:
        raise AssertionError(
            f"{case}: expected exit 0 and matching lock, got {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if EXPECTED_UV_VERSION not in result.stderr:
        raise AssertionError(f"{case}: verifier did not report the expected real uv version: {result.stderr}")
    print(f"PASS {case}: real {EXPECTED_UV_VERSION}, verify-lock exit 0")


def assert_rejected(result: subprocess.CompletedProcess[str], case: str) -> None:
    if result.returncode == 0 or "constraints.txt is stale" not in result.stdout:
        raise AssertionError(
            f"{case}: expected a resolver-produced mismatch and exit 1, got {result.returncode}\n"
            f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        )
    if EXPECTED_UV_VERSION not in result.stderr:
        raise AssertionError(f"{case}: verifier did not report the expected real uv version: {result.stderr}")
    print(f"PASS {case}: real {EXPECTED_UV_VERSION}, verify-lock mismatch exit 1")


def main() -> int:
    version = checked_uv_version()

    # Generate a complete real lock first, then require the verifier to accept it.
    with tempfile.TemporaryDirectory(prefix="c2pro-real-uv-seed-") as temp_dir:
        api_dir = Path(temp_dir) / "apps" / "api"
        api_dir.mkdir(parents=True)
        requirements = api_dir / "requirements.txt"
        constraints = api_dir / "constraints.txt"
        requirements.write_text("requests==2.32.3\n", encoding="utf-8")
        constraints.write_text("", encoding="utf-8")
        compile_seed(requirements, constraints)
        complete_lock = constraints.read_text(encoding="utf-8")
        if "charset-normalizer==" not in complete_lock:
            raise AssertionError("the real resolver did not include requests' charset-normalizer dependency")

    assert_success(verify("requests==2.32.3\n", complete_lock), "complete seeded lock")
    assert_rejected(
        verify("packaging>=24,<26\n", "packaging==23.2\n"),
        "incompatible direct pin",
    )

    # Remove a real transitive pin from the complete lock. uv must add it back,
    # so the verifier detects the byte-for-byte lock mismatch and exits nonzero.
    incomplete_lock = "\n".join(
        line for line in complete_lock.splitlines() if not line.lower().startswith("charset-normalizer==")
    ) + "\n"
    assert_rejected(verify("requests==2.32.3\n", incomplete_lock), "missing transitive dependency pin")
    print(f"All strict real-uv lock checks passed with {version}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

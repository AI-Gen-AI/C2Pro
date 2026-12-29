#!/usr/bin/env python3
"""Verify that apps/api/constraints.txt matches a seeded uv pip compile."""
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQ = ROOT / "requirements.txt"
CONSTRAINTS = ROOT / "constraints.txt"


def run_uv_compile() -> bytes | None:
    """Compile using the existing lock as uv's preference seed."""
    with tempfile.TemporaryDirectory(prefix="c2pro-constraints-") as temp_dir:
        output_path = Path(temp_dir) / "constraints.txt"
        output_path.write_bytes(CONSTRAINTS.read_bytes())
        cmd = [
            "uv", "pip", "compile",
            str(REQ),
            "--python-version", "3.11",
            "--python-platform", "x86_64-unknown-linux-gnu",
            "--no-annotate",
            "--no-header",
            "--output-file", str(output_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode != 0:
            print("uv compile failed:", result.stderr, file=sys.stderr)
            return None

        version = subprocess.run(["uv", "--version"], capture_output=True, text=True)
        print(f"UV_VERSION={version.stdout.strip()}", file=sys.stderr)
        return output_path.read_bytes()


def main() -> int:
    if not CONSTRAINTS.exists():
        print("constraints.txt missing", file=sys.stderr)
        return 1

    generated_bytes = run_uv_compile()
    if generated_bytes is None:
        return 1

    # Byte-for-byte comparison: the check validates resolution, not formatting.
    current_bytes = CONSTRAINTS.read_bytes()
    if current_bytes == generated_bytes:
        print("constraints.txt is up-to-date")
        return 0

    print("constraints.txt is stale; regenerate with:")
    print(
        "uv pip compile apps/api/requirements.txt --python-version 3.11 "
        "--python-platform x86_64-unknown-linux-gnu --no-annotate --no-header "
        "--output-file apps/api/constraints.txt"
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

import importlib.util
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "verify_constraints_locked.py"
SPEC = importlib.util.spec_from_file_location("verify_constraints_locked", SCRIPT)
VERIFY = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = VERIFY
SPEC.loader.exec_module(VERIFY)


def test_uv_compile_uses_existing_constraints_as_output_seed(tmp_path):
    requirements = tmp_path / "requirements.txt"
    constraints = tmp_path / "constraints.txt"
    requirements.write_text("example==1.0\n", encoding="utf-8")
    seed = b"example==1.0\n"
    constraints.write_bytes(seed)
    VERIFY.REQ = requirements
    VERIFY.CONSTRAINTS = constraints

    def fake_run(command, **kwargs):
        if command == ["uv", "--version"]:
            return subprocess.CompletedProcess(command, 0, "uv 0.12.19\n", "")
        output_index = command.index("--output-file") + 1
        output_file = Path(command[output_index])
        assert output_file.read_bytes() == seed
        output_file.write_bytes(seed)
        return subprocess.CompletedProcess(command, 0, "", "")

    with patch.object(VERIFY.subprocess, "run", side_effect=fake_run):
        assert VERIFY.run_uv_compile() == seed


def test_uv_compile_returns_none_when_resolver_fails(tmp_path):
    requirements = tmp_path / "requirements.txt"
    constraints = tmp_path / "constraints.txt"
    requirements.write_text("example==1.0\n", encoding="utf-8")
    constraints.write_text("example==1.0\n", encoding="utf-8")
    VERIFY.REQ = requirements
    VERIFY.CONSTRAINTS = constraints

    failed = subprocess.CompletedProcess(["uv", "pip", "compile"], 1, "", "resolver failed")
    with patch.object(VERIFY.subprocess, "run", return_value=failed):
        assert VERIFY.run_uv_compile() is None

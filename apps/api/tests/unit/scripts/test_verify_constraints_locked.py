"""Regression coverage for the opt-in, base-constrained lock verifier."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "verify_constraints_locked.py"
SPEC = importlib.util.spec_from_file_location("verify_constraints_locked", SCRIPT)
lock = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(lock)

BASE = "a" * 40
CUTOFF = "2026-12-21T00:00:00Z"
BASE_REQUIREMENTS = b"openpyxl==3.1.5 # Excel\nhttpx>=0.28.1\n"
BASE_LOCK = b"httpx==0.28.1\nopenpyxl==3.1.5\n"
NEW_REQUIREMENTS = BASE_REQUIREMENTS + b"formulas==1.3.4 # Excel calculations\n"
NEW_LOCK = b"formulas==1.3.4\n" + BASE_LOCK


def test_fresh_command_keeps_existing_flags(tmp_path):
    output = tmp_path / "constraints.txt"
    assert lock.compile_command(output) == [
        "uv", "pip", "compile", str(lock.REQ), "--python-version", "3.11",
        "--python-platform", "x86_64-unknown-linux-gnu", "--no-annotate", "--no-header",
        "--output-file", str(output),
    ]


def test_legacy_cli_default_is_fresh_mode(monkeypatch):
    invoked = []
    monkeypatch.setattr(lock.sys, "argv", [str(SCRIPT)])
    monkeypatch.setattr(lock, "main", lambda: invoked.append("fresh"))
    lock.cli()
    assert invoked == ["fresh"]


@pytest.mark.parametrize("args", [["--additive-base", BASE], ["--exclude-newer", CUTOFF]])
def test_additive_cli_needs_both_trusted_inputs(monkeypatch, args):
    monkeypatch.setattr(lock.sys, "argv", [str(SCRIPT), *args])
    with pytest.raises(SystemExit, match="2"):
        lock.cli()


def test_additive_inputs_keep_baseline_pins_and_requirements():
    lock.validate_additive_inputs(BASE_REQUIREMENTS, NEW_REQUIREMENTS, BASE_LOCK, NEW_LOCK)


@pytest.mark.parametrize(
    ("requirements", "constraints", "reason"),
    [
        (NEW_REQUIREMENTS, NEW_LOCK.replace(b"httpx==0.28.1", b"httpx==0.28.2"), "pins changed: httpx"),
        (NEW_REQUIREMENTS, NEW_LOCK.replace(b"httpx==0.28.1\n", b""), "removed: httpx"),
        (NEW_REQUIREMENTS.replace(b"httpx>=0.28.1", b"httpx>=0.28.0"), NEW_LOCK, "change or remove"),
        (NEW_REQUIREMENTS.replace(b"httpx>=0.28.1\n", b""), NEW_LOCK, "change or remove"),
        (BASE_REQUIREMENTS, BASE_LOCK, "requires at least one"),
        (BASE_REQUIREMENTS + b"formulas>=1.3.4\n", NEW_LOCK, "unique exact"),
        (BASE_REQUIREMENTS + b"--index-url https://example.com/simple\n", NEW_LOCK, "unique exact"),
        (NEW_REQUIREMENTS + b"Formulas==1.3.4\n", NEW_LOCK, "redeclare"),
        (NEW_REQUIREMENTS, NEW_LOCK + b"OpenPyXL==3.1.5\n", "duplicate pin"),
        (NEW_REQUIREMENTS, NEW_LOCK + b"x==1.0 ; python_version == '3.11'\n", "canonical"),
    ],
)
def test_additive_rejects_non_additive_and_ambiguous_inputs(requirements, constraints, reason):
    with pytest.raises(ValueError, match=reason):
        lock.validate_additive_inputs(BASE_REQUIREMENTS, requirements, BASE_LOCK, constraints)


@pytest.mark.parametrize(
    ("base", "cutoff", "reason"),
    [
        ("HEAD", CUTOFF, "full trusted PR-base"),
        (BASE, "yesterday", "fixed UTC cutoff"),
        (BASE, "9999-01-01T00:00:00Z", "must not be in the future"),
    ],
)
def test_additive_rejects_untrusted_or_unstable_parameters(base, cutoff, reason):
    with pytest.raises(ValueError, match=reason):
        lock.verify_additive(base, cutoff)


@pytest.mark.parametrize("result", ["exact", "extra", "reordered", "resolver-failure", "no-output"])
def test_additive_compiles_from_git_base_without_seeding_candidate(monkeypatch, tmp_path, result):
    requirements = tmp_path / "requirements.txt"
    constraints = tmp_path / "constraints.txt"
    requirements.write_bytes(NEW_REQUIREMENTS)
    constraints.write_bytes(NEW_LOCK)
    monkeypatch.setattr(lock, "REQ", requirements)
    monkeypatch.setattr(lock, "CONSTRAINTS", constraints)
    compiler_calls = []

    def run(command, **kwargs):
        if command[0] == "git":
            assert command[:4] == ["git", "-C", str(lock.ROOT), "show"]
            git_files = {f"{BASE}:apps/api/constraints.txt": BASE_LOCK,
                         f"{BASE}:apps/api/requirements.txt": BASE_REQUIREMENTS}
            return subprocess.CompletedProcess(command, 0, git_files[command[4]], b"")
        compiler_calls.append(command)
        assert command[:4] == ["uv", "pip", "compile", str(requirements)]
        assert "--no-config" in command
        assert command[command.index("--exclude-newer") + 1] == CUTOFF
        assert Path(command[command.index("--constraint") + 1]).read_bytes() == BASE_LOCK
        output = Path(command[command.index("--output-file") + 1])
        assert not output.exists()
        if result == "resolver-failure":
            return subprocess.CompletedProcess(command, 1, "", "dependency conflict")
        if result != "no-output":
            contents = {
                "exact": NEW_LOCK,
                "extra": NEW_LOCK + b"unexpected==1.0\n",
                "reordered": BASE_LOCK + b"formulas==1.3.4\n",
            }[result]
            output.write_bytes(contents)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(lock.subprocess, "run", run)
    if result == "exact":
        lock.verify_additive(BASE, CUTOFF)
    elif result == "no-output":
        with pytest.raises(FileNotFoundError):
            lock.verify_additive(BASE, CUTOFF)
    elif result == "resolver-failure":
        with pytest.raises(ValueError, match="dependency conflict"):
            lock.verify_additive(BASE, CUTOFF)
    else:
        with pytest.raises(ValueError, match="does not exactly match"):
            lock.verify_additive(BASE, CUTOFF)
    assert len(compiler_calls) == 1


def test_additive_missing_base_file_fails_closed(monkeypatch):
    def run(command, **kwargs):
        return subprocess.CompletedProcess(command, 128, b"", b"missing file")

    monkeypatch.setattr(lock.subprocess, "run", run)
    with pytest.raises(ValueError, match="cannot read constraints.txt"):
        lock.verify_additive(BASE, CUTOFF)

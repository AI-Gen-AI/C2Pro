"""Every DSN-gated skip has to name the variable it is waiting for.

``tests/_dsn_skip_guard.py`` fails a skip when the database must exist, but it
recognises a DSN-gated skip by the variable named in the skip reason. A file
that gates on ``os.environ.get("C2PRO_N4_SCRATCH_DSN")`` and writes
``reason="requires disposable migrated PostgreSQL"`` is invisible to the guard:
in CI the whole file skips and the lane stays green without proving anything.

This module is the missing half. It reads the test tree as source, resolves the
names each skip condition depends on (module constants, ``os.getenv`` calls and
one level of imports inside the repository), and fails when a condition depends
on a ``*_DSN`` variable that its reason does not name. It needs no database and
no pytest run, so it holds for files nobody has written yet.

Run it directly to get the list: ``python tests/unit/scripts/test_dsn_skip_reasons.py``.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

API_DIR = Path(__file__).resolve().parents[3]
TESTS_DIR = API_DIR / "tests"

# A database DSN environment variable. SENTRY_DSN and friends are SDK settings,
# not databases, and the guard skips them too; keep the two lists in step by
# keeping the pattern here identical to the one in tests/_dsn_skip_guard.py.
# ``C2PRO_REQUIRE_X_DSN=1`` is a flag that asks for a DSN, not a DSN: naming it
# in a reason would be asking the guard to look for a database in a boolean.
DSN_VARIABLE = re.compile(r"\b((?!C2PRO_REQUIRE_)[A-Z][A-Z0-9_]*_DSN)\b")
_DSN_NAME = re.compile(r"^(?!C2PRO_REQUIRE_)[A-Z][A-Z0-9_]*_DSN$")


def _literal(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _dsn_names_in(node: ast.AST) -> set[str]:
    """DSN variables named literally anywhere in an expression.

    Only string constants count here: a bare ``SCRATCH_DSN`` is a Python name
    whose environment variable is resolved through ``symbols``, and asking the
    reason to name the Python constant instead of the variable would be noise.
    """
    found: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            found.update(DSN_VARIABLE.findall(sub.value))
    return found


def _module_symbols(tree: ast.Module) -> dict[str, set[str]]:
    """Module-level names that stand for a DSN variable."""
    symbols: dict[str, set[str]] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            value = node.value
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
            value = node.value
        else:
            continue
        if value is None:
            continue
        found = _dsn_names_in(value)
        for name in names:
            # A constant whose value names no variable still gates on one when it
            # is itself named like a DSN (``SCRATCH_DSN = build_dsn()``).
            resolved = found or ({name} if _DSN_NAME.match(name) else set())
            if resolved:
                symbols[name] = resolved
    return symbols


_PARSED: dict[Path, ast.Module] = {}


def _parse(path: Path) -> ast.Module | None:
    if path not in _PARSED:
        try:
            _PARSED[path] = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:  # pragma: no cover - a broken file fails its own tests
            return None
    return _PARSED[path]


def _resolve_imports(
    tree: ast.Module, symbols: dict[str, set[str]], seen: set[Path]
) -> dict[str, set[str]]:
    """Follow ``from x import SCRATCH_DSN`` one level, inside the repository."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or not node.module:
            continue
        module_path = API_DIR / Path(*node.module.split("."))
        candidates = [module_path.with_suffix(".py"), module_path / "__init__.py"]
        source = next((path for path in candidates if path.is_file()), None)
        if source is None or source in seen:
            continue
        imported = _parse(source)
        if imported is None:
            continue
        imported_symbols = _module_symbols(imported)
        for alias in node.names:
            target = alias.name
            if target in imported_symbols:
                symbols.setdefault(alias.asname or target, set()).update(imported_symbols[target])
    return symbols


def _skip_sites(tree: ast.Module) -> list[tuple[int, ast.AST, ast.AST | None]]:
    """(line, reason node, condition node) for every skip that can carry a DSN."""
    sites: list[tuple[int, ast.AST, ast.AST | None]] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name == "skipif":
            reason = next((kw.value for kw in node.keywords if kw.arg == "reason"), None)
            condition = node.args[0] if node.args else None
            if reason is not None and condition is not None:
                sites.append((node.lineno, reason, condition))
        elif name == "skip":
            reason = next((kw.value for kw in node.keywords if kw.arg == "reason"), None)
            if reason is None and node.args:
                reason = node.args[0]
            if reason is not None:
                sites.append((node.lineno, reason, None))
    return sites


def _enclosing_condition(tree: ast.Module, lineno: int) -> ast.AST | None:
    """The ``if`` test around a bare ``pytest.skip`` inside a test body."""
    best: tuple[int, ast.AST] | None = None
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.If)
            and node.lineno <= lineno
            and (best is None or node.lineno > best[0])
        ):
            best = (node.lineno, node.test)
    return best[1] if best else None


def find_violations(tests_dir: Path = TESTS_DIR) -> list[str]:
    violations: list[str] = []
    for path in sorted(tests_dir.rglob("*.py")):
        tree = _parse(path)
        if tree is None:
            continue
        symbols = _resolve_imports(tree, _module_symbols(tree), {path})
        for lineno, reason_node, condition in _skip_sites(tree):
            if condition is None:
                condition = _enclosing_condition(tree, lineno)
            if condition is None:
                continue
            names: set[str] = set()
            for node in ast.walk(condition):
                if isinstance(node, ast.Name):
                    names.update(symbols.get(node.id, set()))
                elif isinstance(node, ast.Attribute):
                    names.update(symbols.get(node.attr, set()))
            names.update(_dsn_names_in(condition))
            if not names:
                continue
            reason = _literal(reason_node)
            where = f"{path.relative_to(tests_dir.parent)}:{lineno}"
            if reason is None:
                violations.append(
                    f"{where}: skip reason is not a literal, so no variable can be named"
                )
                continue
            missing = sorted(name for name in names if name not in reason)
            if missing:
                violations.append(f"{where}: reason does not name {', '.join(missing)}: {reason!r}")
    return violations


def test_every_dsn_gated_skip_names_its_variable() -> None:
    """TS-SEC-DSN-001: a skip the guard cannot recognise is a silent pass."""
    violations = find_violations()

    assert not violations, (
        "these skips gate on a DSN variable their reason does not name, so "
        "tests/_dsn_skip_guard.py cannot fail them where the database must exist:\n"
        + "\n".join(violations)
    )


if __name__ == "__main__":
    for violation in find_violations():
        print(violation)

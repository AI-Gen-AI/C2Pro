"""El sembrado del cronograma como se ejecuta de verdad: en un proceso aparte."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from uuid import uuid4

API_ROOT = Path(__file__).resolve().parents[3]


def _run(*flags: str) -> subprocess.CompletedProcess[str]:
    ids = [str(uuid4()) for _ in range(3)]
    return subprocess.run(
        [sys.executable, "-m", "scripts.seed_demo_epc_schedule", "--tenant-id", ids[0],
         "--project-id", ids[1], "--requested-by", ids[2], "--clause-code", "7.2", *flags],
        cwd=API_ROOT, capture_output=True, text=True, timeout=120, check=False,
    )


def test_dry_run_gana_a_confirm():
    result = _run("--approved-by", str(uuid4()), "--dry-run", "--confirm")
    assert result.returncode == 0, result.stderr
    assert '"dry_run": true' in result.stdout


def test_el_punto_de_entrada_es_lo_ultimo_del_script():
    # Lo que se defina después del bloque `__main__` no existe cuando se ejecuta.
    source = (API_ROOT / "scripts/seed_demo_epc_schedule.py").read_text(encoding="utf-8")
    assert source.rstrip().endswith('if __name__ == "__main__":\n    sys.exit(main())')

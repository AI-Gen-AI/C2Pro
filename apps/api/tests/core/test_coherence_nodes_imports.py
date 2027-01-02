"""Import wiring of the coherence graph nodes.

``nodes.py`` sits in ``src.coherence.graph``, so its persistence adapters are
``..adapters``. Both RAG-similarity helpers carried ``...adapters``, which
resolves above ``src.coherence`` and raised ImportError the moment a project
had clauses and ``include_rag_similarity`` on: the whole coherence evaluation
died on an import, not on data.
"""

from __future__ import annotations

import ast
from pathlib import Path

NODES = Path(__file__).resolve().parents[2] / "src" / "coherence" / "graph" / "nodes.py"


def _imports(path: Path) -> list[ast.ImportFrom]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [node for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)]


def test_no_relative_import_climbs_above_the_coherence_package() -> None:
    """Level 1 is ``src.coherence.graph``, level 2 is ``src.coherence``; level 3 escapes."""

    escaping = [
        node
        for node in _imports(NODES)
        if node.level and node.level > 2
    ]

    assert escaping == [], [
        (node.level, node.module, node.lineno) for node in escaping
    ]


def test_the_pgvector_repository_import_target_exists() -> None:
    """The module both helpers import must resolve from the coherence package."""

    from src.coherence.adapters.persistence.pgvector_embedding_repository import (
        PgvectorEmbeddingRepository,
    )

    assert PgvectorEmbeddingRepository.__module__ == (
        "src.coherence.adapters.persistence.pgvector_embedding_repository"
    )

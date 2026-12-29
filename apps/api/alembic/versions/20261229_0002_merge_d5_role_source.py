"""Une las dos cabezas: la fuente contractual D5 y la linea de coste base.

La rama D5 anade 20261225_0001 sobre 20261223_0003; la integracion llega a 20261229_0001
por la misma base. Sin esta revision el grafo queda con dos cabezas y `alembic upgrade
head` no sabe cual seguir. No hay cambios de esquema: solo une las dos lineas.
"""

revision = "20261229_0002"
down_revision = ("20261229_0001", "20261225_0001")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No hay cambios de esquema: solo une las dos cabezas."""


def downgrade() -> None:
    """Deshace la union; las dos migraciones siguen siendo validas por separado."""

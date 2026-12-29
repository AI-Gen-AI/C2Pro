"""Une las dos cabezas: las propuestas de rol y la linea de coste base.

La rama anade 20261223_0005 sobre 20261223_0004; la integracion llega a 20261229_0001 por la
misma base. Sin esta revision el grafo queda con dos cabezas y `alembic upgrade head` no
sabe cual seguir. No hay cambios de esquema: solo une las dos lineas.
"""

revision = "20261229_0003"
down_revision = ("20261229_0001", "20261223_0005")
branch_labels = None
depends_on = None


def upgrade() -> None:
    """No hay cambios de esquema: solo une las dos cabezas."""


def downgrade() -> None:
    """Deshace la union; las dos migraciones siguen siendo validas por separado."""

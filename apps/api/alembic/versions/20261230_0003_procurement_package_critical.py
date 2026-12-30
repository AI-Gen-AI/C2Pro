"""Criticality flag on purchasing packages (banda «Justo» y avisos C4).

La criticidad del paquete se introduce a mano: no se deriva del camino crítico. La columna
es aditiva y no nula con valor por defecto falso, de modo que ningún paquete existente
cambia de banda al migrar: hasta que alguien lo marque, se le aplica el umbral estándar.
"""

from alembic import op

revision = "20261230_0003"
down_revision = "20261230_0002"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261230000300_procurement_package_critical.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.procurement_packages
    ADD COLUMN critical boolean NOT NULL DEFAULT false""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261230_0003_procurement_package_critical.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.procurement_packages WHERE critical) THEN
            RAISE EXCEPTION 'Cannot downgrade after a package is marked critical';
        END IF;
    END $do$""")
    op.execute("ALTER TABLE public.procurement_packages DROP COLUMN critical")

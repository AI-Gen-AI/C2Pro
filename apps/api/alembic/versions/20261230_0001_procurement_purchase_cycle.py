"""Ciclo de compra de D4: días por proyecto, con override por paquete.

«Comprar antes de» es la fecha en obra menos la cadena más larga del recorrido, y esa
cadena empieza por el ciclo de compra. Se guarda por proyecto (15 días por defecto) y el
paquete puede sobrescribirlo cuando su negociación no se parece a la del resto.

Columnas aditivas con valor por defecto: ninguna fila existente cambia de significado.
"""

from alembic import op

revision = "20261230_0001"
down_revision = "20261225_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261230000100_procurement_purchase_cycle.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.projects
    ADD COLUMN purchase_cycle_days integer NOT NULL DEFAULT 15""",
    """ALTER TABLE public.projects
    ADD CONSTRAINT ck_projects_purchase_cycle_days
        CHECK (purchase_cycle_days >= 0)""",
    """ALTER TABLE public.procurement_packages
    ADD COLUMN purchase_cycle_days integer""",
    """ALTER TABLE public.procurement_packages
    ADD CONSTRAINT ck_procurement_packages_purchase_cycle_days
        CHECK (purchase_cycle_days IS NULL OR purchase_cycle_days >= 0)""",
    """COMMENT ON COLUMN public.projects.purchase_cycle_days IS
    'Ciclo de compra de D4 en días: lo que va desde adjudicar hasta que el pedido sale'""",
    """COMMENT ON COLUMN public.procurement_packages.purchase_cycle_days IS
    'Override del ciclo de compra del proyecto; NULL usa el del proyecto'""",
)

DOWNGRADE_STATEMENTS = (
    """ALTER TABLE public.procurement_packages
    DROP CONSTRAINT IF EXISTS ck_procurement_packages_purchase_cycle_days""",
    "ALTER TABLE public.procurement_packages DROP COLUMN IF EXISTS purchase_cycle_days",
    "ALTER TABLE public.projects DROP CONSTRAINT IF EXISTS ck_projects_purchase_cycle_days",
    "ALTER TABLE public.projects DROP COLUMN IF EXISTS purchase_cycle_days",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261230_0001_procurement_purchase_cycle.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )

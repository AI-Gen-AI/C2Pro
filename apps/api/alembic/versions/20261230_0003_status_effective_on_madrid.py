"""El día del proyecto es el de Madrid, también al fechar un hito.

La restricción comparaba `effective_on` con la fecha en UTC, mientras el plan calcula su
`as_of` con el día de Madrid. Entre las 00:00 y las 02:00 de Madrid, un hito fechado «hoy»
pasaba el plan y lo rechazaba la base (o al revés). Se alinean los dos con la zona del
proyecto.
"""

from alembic import op

revision = "20261230_0003"
down_revision = "20261225_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261230000300_status_effective_on_madrid.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.procurement_package_status_history
    DROP CONSTRAINT IF EXISTS ck_procurement_status_effective_date""",
    """ALTER TABLE public.procurement_package_status_history
    ADD CONSTRAINT ck_procurement_status_effective_date
        CHECK (effective_on <= ((recorded_at AT TIME ZONE 'Europe/Madrid')::date))""",
)

DOWNGRADE_STATEMENTS = (
    """ALTER TABLE public.procurement_package_status_history
    DROP CONSTRAINT IF EXISTS ck_procurement_status_effective_date""",
    """ALTER TABLE public.procurement_package_status_history
    ADD CONSTRAINT ck_procurement_status_effective_date
        CHECK (effective_on <= (recorded_at AT TIME ZONE 'UTC')::date)""",
)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261230_0003_status_effective_on_madrid.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )

"""Marca de provisión mensual de los topes N4.

`n4_budget_buckets` tiene FORCE RLS y nadie creaba los ámbitos del mes nuevo, así que
el día 1 cada análisis se paraba con `BUDGET_OR_RESERVATION_UNAVAILABLE`. La tarea de
mantenimiento copia los topes del periodo anterior, pero necesita saber si un periodo
ya se provisionó: sin esa marca no puede distinguir «mes nuevo» de «un operador borró
los topes para frenar el gasto», y volvería a crearlos.

Tabla de solo dos claves más contadores: no guarda importes ni contenido, y no lleva
RLS porque la tarea que la escribe recorre todos los tenants a propósito.
"""

from alembic import op

revision = "20270101_0001"
down_revision = "20261230_0004"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20270101000100_n4_budget_rollovers.sql"

UPGRADE_STATEMENTS = (
    """CREATE TABLE public.n4_budget_rollovers (
    tenant_id uuid NOT NULL,
    period_key varchar(16) NOT NULL,
    source_period varchar(16) NOT NULL,
    copied integer NOT NULL DEFAULT 0,
    provisioned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, period_key),
    CONSTRAINT ck_n4_budget_rollovers_period CHECK (length(btrim(period_key)) > 0),
    CONSTRAINT ck_n4_budget_rollovers_source CHECK (length(btrim(source_period)) > 0),
    CONSTRAINT ck_n4_budget_rollovers_copied CHECK (copied >= 0)
)""",
    """COMMENT ON TABLE public.n4_budget_rollovers IS
    'Periodos de presupuesto N4 ya provisionados: evita recrear un tope que se borró a propósito'""",
)

DOWNGRADE_STATEMENTS = ("DROP TABLE IF EXISTS public.n4_budget_rollovers",)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20270101_0001_n4_budget_rollovers.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )

"""Approved cost baseline lines hanging from contracted parts of a package (C2 entrega 2b).

Three amounts per package and per WBS node:
- contracted: existing `contracted` role in budget_forecast_lines.
- approved cost baseline: new `cost_baseline` role (never `forecast`, which mixes the
  parser cost with the updated forecast).
- purchased: `procurement_packages.amount` (already merged in 20261228_0001).

A cost line hangs from a contracted part by an explicit parent reference, never by an
item_code prefix: `3.2.10` would fall under `3.2.1` and a repeated code across documents
would take another document's cost.
"""

from alembic import op

revision = "20261229_0001"
down_revision = "20261228_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261229000100_procurement_cost_baseline.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.budget_forecast_sources
    DROP CONSTRAINT budget_forecast_sources_role_check,
    ADD CONSTRAINT budget_forecast_sources_role_check
        CHECK (role IN ('contracted', 'forecast', 'cost_baseline'))""",
    """ALTER TABLE public.procurement_package_budget_lines
    DROP CONSTRAINT procurement_package_budget_lines_role_check,
    ADD CONSTRAINT procurement_package_budget_lines_role_check
        CHECK (role IN ('contracted', 'cost_baseline'))""",
    """ALTER TABLE public.procurement_package_budget_lines
    ADD COLUMN parent_budget_line_id uuid""",
    """ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT uq_procurement_package_budget_line_identity
        UNIQUE (tenant_id, project_id, package_id, id)""",
    """ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT fk_procurement_package_budget_line_parent
        FOREIGN KEY (tenant_id, project_id, package_id, parent_budget_line_id)
        REFERENCES public.procurement_package_budget_lines (tenant_id, project_id, package_id, id)
        ON DELETE RESTRICT""",
    # Solo una linea de coste puede colgar de otra: la partida contratada nunca tiene padre.
    """ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT ck_procurement_package_budget_line_parent
        CHECK ((role = 'contracted' AND parent_budget_line_id IS NULL) OR role = 'cost_baseline')""",
    """ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT ck_procurement_package_budget_line_parent_not_self
        CHECK (parent_budget_line_id IS NULL OR parent_budget_line_id <> id)""",
    """CREATE INDEX ix_procurement_package_budget_lines_parent
    ON public.procurement_package_budget_lines (tenant_id, project_id, package_id, parent_budget_line_id)
    WHERE parent_budget_line_id IS NOT NULL""",
    """COMMENT ON COLUMN public.procurement_package_budget_lines.parent_budget_line_id IS
    'Partida contratada de la que cuelga esta linea de coste; NULL en el contratado y en el coste sin partida'""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261229_0001_procurement_cost_baseline.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (
            SELECT 1 FROM public.procurement_package_budget_lines WHERE role = 'cost_baseline'
        ) THEN
            RAISE EXCEPTION 'Cannot downgrade after approved cost baseline lines are linked';
        END IF;
    END $do$""")
    op.execute(
        "DROP INDEX IF EXISTS public.ix_procurement_package_budget_lines_parent"
    )
    op.execute("""ALTER TABLE public.procurement_package_budget_lines
        DROP CONSTRAINT ck_procurement_package_budget_line_parent_not_self,
        DROP CONSTRAINT ck_procurement_package_budget_line_parent,
        DROP CONSTRAINT fk_procurement_package_budget_line_parent,
        DROP CONSTRAINT uq_procurement_package_budget_line_identity,
        DROP COLUMN parent_budget_line_id""")
    op.execute("""ALTER TABLE public.procurement_package_budget_lines
        DROP CONSTRAINT procurement_package_budget_lines_role_check,
        ADD CONSTRAINT procurement_package_budget_lines_role_check CHECK (role = 'contracted')""")
    op.execute("""ALTER TABLE public.budget_forecast_sources
        DROP CONSTRAINT budget_forecast_sources_role_check,
        ADD CONSTRAINT budget_forecast_sources_role_check
            CHECK (role IN ('contracted', 'forecast'))""")

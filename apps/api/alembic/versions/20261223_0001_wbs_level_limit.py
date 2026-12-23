"""Store the project WBS level limit (ADR-037 D1).

Revision ID: 20261223_0001
Revises: 20261220_0004
"""

from alembic import op

revision = "20261223_0001"
down_revision = "20261220_0004"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261223000100_wbs_level_limit.sql"
UPGRADE_STATEMENTS = (
    "ALTER TABLE public.projects ADD COLUMN wbs_max_levels smallint NOT NULL DEFAULT 4",
    "ALTER TABLE public.projects ADD CONSTRAINT ck_projects_wbs_max_levels "
    "CHECK (wbs_max_levels BETWEEN 1 AND 5)",
)


def supabase_sql() -> str:
    return "-- Mirror of 20261223_0001_wbs_level_limit.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.projects WHERE wbs_max_levels <> 4) THEN
            RAISE EXCEPTION 'Cannot downgrade with non-default project WBS level limits';
        END IF;
    END $do$""")
    op.execute("ALTER TABLE public.projects DROP CONSTRAINT ck_projects_wbs_max_levels")
    op.execute("ALTER TABLE public.projects DROP COLUMN wbs_max_levels")

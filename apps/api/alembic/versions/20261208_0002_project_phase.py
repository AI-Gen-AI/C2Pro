"""Add optional contractual project phase without changing lifecycle status.

Revision ID: 20261208_0002
Revises: 20261208_0001
"""

from alembic import op

revision = "20261208_0002"
down_revision = "20261208_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261208000200_project_phase.sql"
UPGRADE_STATEMENTS = (
    "ALTER TABLE public.projects ADD COLUMN project_phase varchar(32) NULL",
    "ALTER TABLE public.projects ADD CONSTRAINT ck_projects_project_phase CHECK ("
    "project_phase IS NULL OR project_phase IN "
    "('OFERTA', 'NEGOCIACION', 'FIRMADO', 'EJECUCION'))",
)


def supabase_sql() -> str:
    return "-- Mirror of 20261208_0002_project_phase.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    # Do not silently erase business decisions recorded after upgrade.
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.projects WHERE project_phase IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot downgrade with recorded project phases';
        END IF;
    END $do$""")
    op.execute("ALTER TABLE public.projects DROP CONSTRAINT ck_projects_project_phase")
    op.execute("ALTER TABLE public.projects DROP COLUMN project_phase")

"""Add optional, bounded N4 contract failure detail without changing coverage.

Revision ID: 20261202_0001
Revises: 20261118_0001
"""
from alembic import op

revision = "20261202_0001"
down_revision = "20261118_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261202000100_n4_blocked_detail.sql"
UPGRADE_STATEMENTS = (
    "ALTER TABLE public.n4_extraction_windows ADD COLUMN blocked_detail varchar(256) NULL",
    "ALTER TABLE public.n4_extraction_windows ADD CONSTRAINT ck_n4_blocked_detail "
    "CHECK (blocked_detail IS NULL OR "
    "(blocked_reason IS NOT DISTINCT FROM 'INVALID_PROVIDER_ENVELOPE' AND length(btrim(blocked_detail)) > 0))",
)


def supabase_sql() -> str:
    return "-- Mirror of 20261202_0001_n4_blocked_detail.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.n4_extraction_windows WHERE blocked_detail IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot downgrade with recorded N4 failure evidence';
        END IF;
    END $do$""")
    op.execute("ALTER TABLE public.n4_extraction_windows DROP CONSTRAINT ck_n4_blocked_detail")
    op.execute("ALTER TABLE public.n4_extraction_windows DROP COLUMN blocked_detail")

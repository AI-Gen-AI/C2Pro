"""Persist the source activity behind a deadline's schedule proposal."""

from alembic import op

revision = "20261220_0003"
down_revision = "20261220_0002"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    """ALTER TABLE contract_deadlines ADD COLUMN schedule_match jsonb
        CHECK (schedule_match IS NULL OR jsonb_typeof(schedule_match) = 'object')""",
)


def supabase_sql() -> str:
    return "".join(statement + ";\n" for statement in UPGRADE_STATEMENTS)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("ALTER TABLE contract_deadlines DROP COLUMN schedule_match")

"""Terminal ``blocked`` projection state + reason for trusted_projection_index.

Revision ID: 20261219_0001
Revises: 20261208_0002

JV1 verified-subset decision. A ProjectGraph run whose canonical state cannot be
projected from the source (no physical clauses, missing clause revisions,
reconciliation required) is a DETERMINISTIC block: retrying cannot change the
outcome, so it must not burn the bounded reconcile retries and then sit
``pending`` forever. The run now records the obligation as ``blocked`` with a
machine-readable reason in ``projection_detail`` (jsonb).

Why a migration instead of the existing ``materialization_detail`` JSON column:
``materialization_*`` is the independent C3b-1 obligation with its own state
machine; overloading it would couple two obligations. ``projection_state`` is
the column the reconciler selects on, so a first-class state keeps the
``pending`` scan index small and the terminal state queryable by operators.

Internal ``system_recovery`` routing table: no RLS (revoked from PUBLIC, same as
before), no business data. Only a CHECK constraint is widened and one nullable
column added; existing rows are untouched.

Supabase CLI mirror: supabase/migrations/20261219000100_projection_blocked_state.sql,
rendered from ``UPGRADE_STATEMENTS`` by ``supabase_sql()`` (parity is tested).
"""

from alembic import op

revision = "20261219_0001"
down_revision = "20261208_0002"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261219000100_projection_blocked_state.sql"

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE system_recovery.trusted_projection_index "
    "ADD COLUMN projection_detail jsonb NULL",
    "ALTER TABLE system_recovery.trusted_projection_index "
    "DROP CONSTRAINT ck_trusted_projection_index_state",
    "ALTER TABLE system_recovery.trusted_projection_index "
    "ADD CONSTRAINT ck_trusted_projection_index_state "
    "CHECK (projection_state IN ('pending','projected','obsolete','blocked'))",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = (
    # A blocked row has no pre-migration equivalent: it is an unacknowledged
    # obligation, i.e. 'pending' (exactly what it was before this migration).
    "UPDATE system_recovery.trusted_projection_index "
    "SET projection_state = 'pending' WHERE projection_state = 'blocked'",
    "ALTER TABLE system_recovery.trusted_projection_index "
    "DROP CONSTRAINT ck_trusted_projection_index_state",
    "ALTER TABLE system_recovery.trusted_projection_index "
    "ADD CONSTRAINT ck_trusted_projection_index_state "
    "CHECK (projection_state IN ('pending','projected','obsolete'))",
    "ALTER TABLE system_recovery.trusted_projection_index DROP COLUMN projection_detail",
)


def supabase_sql() -> str:
    return "-- Mirror of 20261219_0001_projection_blocked_state.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)

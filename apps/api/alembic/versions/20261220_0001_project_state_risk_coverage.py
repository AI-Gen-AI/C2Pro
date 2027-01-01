"""Persist verified-subset RiskCoverage WITH the canonical ProjectState.

Revision ID: 20261220_0001
Revises: 20261219_0001

JV1 G5 P1-a. Coverage was inherited from the previous snapshot, so a scorer
could apply it to a different state or, with no prior snapshot, fall back to a
clean assessment. The coverage now lives on ``project_states`` (nullable jsonb,
bound to the state by ``state_fingerprint``) and every scorer path reads it
from the state it scores. NULL = unknown coverage (never complete/clean).

Existing rows stay NULL (not guessed); the next graph run heals a state whose
entities are unchanged. No RLS/policy change: a nullable column on an existing
tenant-scoped table.

Supabase CLI mirror: supabase/migrations/20261220000100_project_state_risk_coverage.sql
rendered from ``UPGRADE_STATEMENTS`` by ``supabase_sql()`` (parity is tested).
"""

from alembic import op

revision = "20261220_0001"
down_revision = "20261219_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261220000100_project_state_risk_coverage.sql"

UPGRADE_STATEMENTS: tuple[str, ...] = (
    "ALTER TABLE public.project_states ADD COLUMN risk_coverage jsonb NULL",
)

DOWNGRADE_STATEMENTS: tuple[str, ...] = ("ALTER TABLE public.project_states DROP COLUMN risk_coverage",)


def supabase_sql() -> str:
    return "-- Mirror of 20261220_0001_project_state_risk_coverage.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)

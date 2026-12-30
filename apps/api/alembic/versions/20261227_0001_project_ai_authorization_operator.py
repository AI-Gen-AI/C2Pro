"""Record which operator ran the audited project AI consent command.

The consent event already carries the administrator who decided (``actor_id``) and the customer
authorization it relies on. The operator who ran the one-shot command can be a different person,
and the pilot needs that trace. Additive only: a nullable column with a length check, so existing
rows and the API path (no operator) keep working unchanged.

Revision ID: 20261227_0001
Revises: 20261225_0002
"""
from __future__ import annotations

from alembic import op

revision = "20261227_0001"
down_revision = "20261225_0002"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261227000100_project_ai_authorization_operator.sql"

_ADD_COLUMN = (
    "ALTER TABLE public.project_ai_authorization_events "
    "ADD COLUMN operator_identity text NULL"
)
_ADD_CHECK = (
    "ALTER TABLE public.project_ai_authorization_events "
    "ADD CONSTRAINT ck_project_ai_operator_identity "
    "CHECK (operator_identity IS NULL "
    "OR length(btrim(operator_identity)) BETWEEN 1 AND 128)"
)


def upgrade() -> None:
    op.execute(_ADD_COLUMN)
    op.execute(_ADD_CHECK)


def downgrade() -> None:
    op.execute(
        "ALTER TABLE public.project_ai_authorization_events "
        "DROP CONSTRAINT IF EXISTS ck_project_ai_operator_identity"
    )
    op.execute(
        "ALTER TABLE public.project_ai_authorization_events "
        "DROP COLUMN IF EXISTS operator_identity"
    )

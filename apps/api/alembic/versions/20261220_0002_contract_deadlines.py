"""Revision-bound temporal alerts."""

from alembic import op

revision = "20261220_0002"
down_revision = "20261220_0001"
branch_labels = None
depends_on = None

UPGRADE_STATEMENTS = (
    """CREATE TABLE contract_deadlines (
        id uuid PRIMARY KEY,
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
        document_id uuid NOT NULL,
        revision_id uuid NOT NULL,
        clause_id uuid NOT NULL REFERENCES clauses(id) ON DELETE CASCADE,
        title text NOT NULL,
        quote text NOT NULL,
        page integer NOT NULL CHECK (page > 0),
        page_end integer NOT NULL CHECK (page_end >= page),
        due_date date,
        unresolved_reason text,
        user_status text NOT NULL DEFAULT 'unconfirmed'
            CHECK (user_status IN ('unconfirmed', 'on_track', 'at_risk', 'completed')),
        severity text CHECK (severity IN ('low', 'medium', 'high', 'critical')),
        evaluated_as_of date,
        retired boolean NOT NULL DEFAULT false,
        created_at timestamptz NOT NULL DEFAULT now(),
        FOREIGN KEY (revision_id, document_id, project_id, tenant_id)
            REFERENCES document_revisions(revision_id, document_id, project_id, tenant_id)
            ON DELETE CASCADE,
        CHECK ((due_date IS NULL) = (unresolved_reason IS NOT NULL))
    )""",
    "CREATE INDEX ix_contract_deadlines_scope ON contract_deadlines (tenant_id, project_id, retired)",
    """CREATE TABLE contract_deadline_history (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        deadline_id uuid NOT NULL REFERENCES contract_deadlines(id) ON DELETE CASCADE,
        tenant_id uuid NOT NULL,
        event_type text NOT NULL CHECK (event_type IN ('severity', 'status', 'retired')),
        previous_value text,
        new_value text,
        as_of date NOT NULL,
        reason text NOT NULL,
        actor_id uuid,
        created_at timestamptz NOT NULL DEFAULT now()
    )""",
    "CREATE INDEX ix_contract_deadline_history_scope ON contract_deadline_history (tenant_id, deadline_id, id)",
    "ALTER TABLE contract_deadlines ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE contract_deadlines FORCE ROW LEVEL SECURITY",
    """CREATE POLICY contract_deadlines_tenant ON contract_deadlines
        USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)""",
    "ALTER TABLE contract_deadline_history ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE contract_deadline_history FORCE ROW LEVEL SECURITY",
    """CREATE POLICY contract_deadline_history_tenant ON contract_deadline_history
        USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
        WITH CHECK (
            tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid
            AND EXISTS (SELECT 1 FROM contract_deadlines d
                WHERE d.id = deadline_id AND d.tenant_id = contract_deadline_history.tenant_id)
        )""",
)


def supabase_sql() -> str:
    return "".join(statement + ";\n" for statement in UPGRADE_STATEMENTS)


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TABLE contract_deadline_history")
    op.execute("DROP TABLE contract_deadlines")

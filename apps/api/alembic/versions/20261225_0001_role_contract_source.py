"""D5 project-scoped opt-in, closed inventory binding and activation audit."""

from alembic import op

revision = "20261225_0001"
down_revision = "20261223_0005"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261229000300_role_contract_source.sql"
_TABLES = ("project_role_contract_administrators", "project_role_contract_activations")
_TENANT = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"

UPGRADE_STATEMENTS = (
    """
CREATE TABLE public.project_role_contract_administrators (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    user_id uuid NOT NULL REFERENCES public.users (id) ON DELETE RESTRICT,
    PRIMARY KEY (tenant_id, project_id, user_id),
    FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects (tenant_id, id) ON DELETE RESTRICT
)
""",
    """
CREATE TABLE public.project_role_contract_activations (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    activated_by uuid NOT NULL REFERENCES public.users (id) ON DELETE RESTRICT,
    activated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    activate_reason varchar(32) NOT NULL CHECK (activate_reason IN ('approved_contract_review')),
    manifest jsonb NOT NULL CHECK (jsonb_typeof(manifest) = 'array' AND jsonb_array_length(manifest) BETWEEN 1 AND 120),
    revoked_by uuid REFERENCES public.users (id) ON DELETE RESTRICT,
    revoked_at timestamptz,
    revoke_reason varchar(32) CHECK (revoke_reason IN ('source_changed', 'permission_withdrawn', 'other_policy')),
    FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects (tenant_id, id) ON DELETE RESTRICT,
    CHECK ((revoked_by IS NULL AND revoked_at IS NULL AND revoke_reason IS NULL) OR
           (revoked_by IS NOT NULL AND revoked_at >= activated_at AND revoked_at IS NOT NULL AND revoke_reason IS NOT NULL))
)
""",
    """
CREATE UNIQUE INDEX uq_project_role_contract_active
ON public.project_role_contract_activations (tenant_id, project_id) WHERE revoked_at IS NULL
""",
    *(
        statement
        for table in _TABLES
        for statement in (
            f"REVOKE ALL ON public.{table} FROM PUBLIC",
            f"""DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.{table} FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.{table} FROM authenticated;
                END IF;
            END $$""",
            f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
            f"CREATE POLICY {table}_tenant_isolation ON public.{table} USING ({_TENANT}) WITH CHECK ({_TENANT})",
        )
    ),
    """
CREATE FUNCTION public.project_role_contract_guard_audit() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'D5_AUDIT_APPEND_ONLY';
    END IF;
    IF TG_OP = 'INSERT' THEN
        IF NEW.revoked_by IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'D5_INVALID_ACTIVATION';
        END IF;
        NEW.activated_at := clock_timestamp();
        PERFORM 1 FROM public.project_role_contract_administrators a
        JOIN public.users u ON u.id = a.user_id AND u.tenant_id = a.tenant_id
        WHERE a.tenant_id = NEW.tenant_id AND a.project_id = NEW.project_id AND a.user_id = NEW.activated_by
            AND u.is_active AND u.role::text IN ('admin', 'user')
        FOR SHARE OF u, a NOWAIT;
    ELSE
        IF OLD.revoked_by IS NOT NULL OR NEW.revoked_by IS NULL OR
           (NEW.id, NEW.tenant_id, NEW.project_id, NEW.activated_by, NEW.activated_at, NEW.activate_reason, NEW.manifest)
            IS DISTINCT FROM
           (OLD.id, OLD.tenant_id, OLD.project_id, OLD.activated_by, OLD.activated_at, OLD.activate_reason, OLD.manifest) THEN
            RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'D5_AUDIT_APPEND_ONLY';
        END IF;
        NEW.revoked_at := clock_timestamp();
        PERFORM 1 FROM public.project_role_contract_administrators a
        JOIN public.users u ON u.id = a.user_id AND u.tenant_id = a.tenant_id
        WHERE a.tenant_id = NEW.tenant_id AND a.project_id = NEW.project_id AND a.user_id = NEW.revoked_by
            AND u.is_active AND u.role::text IN ('admin', 'user')
        FOR SHARE OF u, a NOWAIT;
    END IF;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'D5_PROJECT_ADMIN_REQUIRED';
    END IF;
    RETURN NEW;
END
$fn$
""",
    """
CREATE TRIGGER trg_project_role_contract_guard_audit
BEFORE INSERT OR UPDATE OR DELETE ON public.project_role_contract_activations
FOR EACH ROW EXECUTE FUNCTION public.project_role_contract_guard_audit()
""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261225_0001_role_contract_source.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    # Bajar con activaciones o administradores dentro perderia en silencio la fuente contractual
    # de un proyecto: mejor negarse y que alguien lo mire.
    op.execute(f"""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.{_TABLES[1]}) OR EXISTS (SELECT 1 FROM public.{_TABLES[0]}) THEN
            RAISE EXCEPTION 'Cannot downgrade once the contract source has activations or administrators';
        END IF;
    END $do$""")
    op.execute("DROP TABLE public.project_role_contract_activations")
    op.execute("DROP FUNCTION public.project_role_contract_guard_audit()")
    op.execute("DROP TABLE public.project_role_contract_administrators")

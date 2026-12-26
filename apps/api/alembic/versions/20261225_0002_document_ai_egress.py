"""TS-SEC-AI-EGRESS-001: explicit project administrators and append-only consent events."""

from alembic import op

revision = "20261225_0002"
down_revision = "20261223_0004"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261225000200_document_ai_egress.sql"
_REGISTRY = "project_ai_customer_authorizations"
_TABLES = ("project_ai_admin_assignments", _REGISTRY, "project_ai_authorization_events")
_TENANT = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"

UPGRADE_STATEMENTS = (
    """CREATE TABLE public.project_ai_admin_assignments (
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        PRIMARY KEY (tenant_id,project_id,user_id),
        FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE public.project_ai_customer_authorizations (
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        id uuid NOT NULL,
        evidence_locator text NOT NULL CHECK (length(btrim(evidence_locator)) BETWEEN 1 AND 256),
        verified_by text NOT NULL CHECK (length(btrim(verified_by)) BETWEEN 1 AND 128),
        verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        valid_from timestamptz NOT NULL,
        valid_until timestamptz NOT NULL,
        revoked_at timestamptz,
        CHECK (valid_from < valid_until AND verified_at < valid_until),
        PRIMARY KEY (tenant_id,project_id,id),
        FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE RESTRICT
    )""",
    """CREATE TABLE public.project_ai_authorization_events (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        actor_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        decided_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        project_sequence bigint NOT NULL CHECK (project_sequence > 0),
        kind text NOT NULL CHECK (kind IN ('grant','revoke')),
        reason text NOT NULL,
        customer_authorization_ref uuid,
        CHECK ((kind = 'grant' AND reason = 'customer_authorized' AND customer_authorization_ref IS NOT NULL) OR
             (kind = 'revoke' AND reason IN ('customer_withdrew','scope_changed','policy_hold')
                AND customer_authorization_ref IS NULL)),
        FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE RESTRICT,
        FOREIGN KEY (tenant_id,project_id,customer_authorization_ref)
          REFERENCES public.project_ai_customer_authorizations(tenant_id,project_id,id) ON DELETE RESTRICT,
        UNIQUE (tenant_id,project_id,project_sequence)
    )""",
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
            (
                f"CREATE POLICY {table}_tenant_isolation ON public.{table} FOR SELECT USING ({_TENANT})"
                if table == _REGISTRY
                else f"CREATE POLICY {table}_tenant_isolation ON public.{table} USING ({_TENANT}) WITH CHECK ({_TENANT})"
            ),
        )
    ),
    """CREATE FUNCTION public.fence_project_ai_customer_evidence() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'PROJECT_AI_EVIDENCE_IMMUTABLE';
      END IF;
      IF TG_OP = 'INSERT' THEN
        IF NEW.revoked_at IS NOT NULL THEN
          RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'PROJECT_AI_EVIDENCE_IMMUTABLE';
        END IF;
        NEW.verified_at = clock_timestamp();
      ELSE
        IF OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL
          OR (to_jsonb(NEW) - 'revoked_at') IS DISTINCT FROM (to_jsonb(OLD) - 'revoked_at') THEN
          RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'PROJECT_AI_EVIDENCE_IMMUTABLE';
        END IF;
        NEW.revoked_at = clock_timestamp();
      END IF;
      PERFORM 1 FROM public.projects p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
        FOR NO KEY UPDATE NOWAIT;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'PROJECT_AI_PROJECT_REQUIRED';
      END IF;
      RETURN NEW;
    END $fn$""",
    """CREATE TRIGGER trg_project_ai_customer_evidence_fence
       BEFORE INSERT OR UPDATE OR DELETE ON public.project_ai_customer_authorizations
       FOR EACH ROW EXECUTE FUNCTION public.fence_project_ai_customer_evidence()""",
    """CREATE FUNCTION public.enforce_project_ai_event_authority() RETURNS trigger
    LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
    BEGIN
      IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'PROJECT_AI_AUDIT_APPEND_ONLY';
      END IF;
      PERFORM 1 FROM public.projects p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
        FOR NO KEY UPDATE NOWAIT;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'PROJECT_AI_ADMIN_REQUIRED';
      END IF;
      PERFORM 1 FROM public.project_ai_admin_assignments a JOIN public.users u
        ON u.tenant_id = a.tenant_id AND u.id = a.user_id
        WHERE a.tenant_id = NEW.tenant_id AND a.project_id = NEW.project_id AND a.user_id = NEW.actor_id
         AND u.is_active AND u.role::text IN ('admin','user')
        FOR SHARE OF a, u NOWAIT;
      IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'PROJECT_AI_ADMIN_REQUIRED';
      END IF;
      IF NEW.kind = 'grant' AND NOT EXISTS (
        SELECT 1 FROM public.project_ai_customer_authorizations c
        WHERE c.tenant_id = NEW.tenant_id AND c.project_id = NEW.project_id
          AND c.id = NEW.customer_authorization_ref AND c.revoked_at IS NULL
          AND c.valid_from <= clock_timestamp() AND clock_timestamp() < c.valid_until
      ) THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'PROJECT_AI_EVIDENCE_REQUIRED';
      END IF;
      SELECT COALESCE(MAX(project_sequence), 0) + 1 INTO NEW.project_sequence
        FROM public.project_ai_authorization_events
        WHERE tenant_id = NEW.tenant_id AND project_id = NEW.project_id;
      NEW.decided_at = clock_timestamp();
      RETURN NEW;
    END $fn$""",
    """CREATE TRIGGER trg_project_ai_authorization_append_only
       BEFORE INSERT OR UPDATE OR DELETE ON public.project_ai_authorization_events
       FOR EACH ROW EXECUTE FUNCTION public.enforce_project_ai_event_authority()""",
)


def supabase_sql() -> str:
    header = f"-- Mirror of apps/api/alembic/versions/{revision}_document_ai_egress.py\n\n"
    return header + ";\n\n".join(statement.strip() for statement in UPGRADE_STATEMENTS) + ";\n"


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $$ BEGIN
        PERFORM set_config('row_security','off',true);
        IF EXISTS (SELECT 1 FROM public.project_ai_authorization_events)
            OR EXISTS (SELECT 1 FROM public.project_ai_admin_assignments)
            OR EXISTS (SELECT 1 FROM public.project_ai_customer_authorizations) THEN
            RAISE EXCEPTION 'Cannot downgrade project AI authorization with operational records';
        END IF;
    END $$""")
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.enforce_project_ai_event_authority()")
    op.execute("DROP FUNCTION public.fence_project_ai_customer_evidence()")

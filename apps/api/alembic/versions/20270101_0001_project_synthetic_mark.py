"""Marca de proyecto con datos sintéticos (exención de la autorización de cliente, ADR-038).

Un proyecto marcado como sintético/de prueba no exige autorización de cliente para enviar sus
documentos al proveedor de IA: no hay cliente cuyo consentimiento recabar. El resto de la puerta
(atestación del destino, administradores de IA, pantalla de consentimiento) no cambia.

La marca es un registro append-only, no una columna booleana: la última decisión manda, y quién la
tomó, cuándo y por qué queda auditado. Solo un administrador activo del tenant puede declararla o
retirarla (la operación ejecuta el comando auditado). El trigger toma el mismo bloqueo que la
puerta de salida, de modo que una declaración y un envío en curso no se cruzan.

Revision ID: 20270101_0001
Revises: 20261230_0004
"""
from __future__ import annotations

from alembic import op

revision = "20270101_0001"
down_revision = "20261230_0004"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20270101000100_project_synthetic_mark.sql"

UPGRADE_STATEMENTS = (
    """CREATE TABLE public.project_synthetic_data_declarations (
        id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        actor_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        operator_identity text NOT NULL,
        kind text NOT NULL,
        reason text NOT NULL,
        declared_at timestamptz NOT NULL DEFAULT clock_timestamp(),
        declaration_sequence bigint NOT NULL,
        CONSTRAINT ck_project_synthetic_operator
            CHECK (length(btrim(operator_identity)) BETWEEN 1 AND 128),
        CONSTRAINT ck_project_synthetic_kind CHECK (kind IN ('declare','withdraw')),
        CONSTRAINT ck_project_synthetic_reason
            CHECK (length(btrim(reason)) BETWEEN 1 AND 256),
        CONSTRAINT ck_project_synthetic_sequence CHECK (declaration_sequence > 0),
        FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id)
            ON DELETE RESTRICT,
        UNIQUE (tenant_id,project_id,declaration_sequence)
    )""",
    "REVOKE ALL ON public.project_synthetic_data_declarations FROM PUBLIC",
    """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.project_synthetic_data_declarations FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.project_synthetic_data_declarations FROM authenticated;
        END IF;
    END $$""",
    "ALTER TABLE public.project_synthetic_data_declarations ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.project_synthetic_data_declarations FORCE ROW LEVEL SECURITY",
    """CREATE POLICY project_synthetic_data_declarations_tenant_isolation
        ON public.project_synthetic_data_declarations
        USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)""",
    """CREATE FUNCTION public.enforce_project_synthetic_declaration_authority() RETURNS trigger
        LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
        BEGIN
          IF TG_OP <> 'INSERT' THEN
            RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
              MESSAGE = 'PROJECT_SYNTHETIC_DECLARATION_APPEND_ONLY';
          END IF;
          -- Same interlock as the consent events: mutually exclusive with an in-flight dispatch.
          PERFORM 1 FROM public.projects p
            WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id
            FOR NO KEY UPDATE NOWAIT;
          IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
              MESSAGE = 'PROJECT_SYNTHETIC_PROJECT_REQUIRED';
          END IF;
          -- Only an active tenant administrator declares or withdraws the mark: a project member
          -- must not be able to exempt their own project from the customer authorization.
          PERFORM 1 FROM public.users u
            WHERE u.tenant_id = NEW.tenant_id AND u.id = NEW.actor_id
              AND u.is_active AND u.role::text = 'admin'
            FOR SHARE OF u NOWAIT;
          IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
              MESSAGE = 'PROJECT_SYNTHETIC_ADMIN_REQUIRED';
          END IF;
          -- The mark waives the customer authorization only while the project has none: an
          -- authorization registered by operation, a grant or a revocation is client history, and
          -- a revocation must prevail over the mark.
          IF NEW.kind = 'declare' AND (
            EXISTS (SELECT 1 FROM public.project_ai_authorization_events e
                     WHERE e.tenant_id = NEW.tenant_id AND e.project_id = NEW.project_id)
            OR EXISTS (SELECT 1 FROM public.project_ai_customer_authorizations c
                        WHERE c.tenant_id = NEW.tenant_id AND c.project_id = NEW.project_id)
          ) THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation',
              MESSAGE = 'PROJECT_SYNTHETIC_CUSTOMER_HISTORY';
          END IF;
          SELECT COALESCE(MAX(declaration_sequence), 0) + 1 INTO NEW.declaration_sequence
            FROM public.project_synthetic_data_declarations
            WHERE tenant_id = NEW.tenant_id AND project_id = NEW.project_id;
          NEW.declared_at = clock_timestamp();
          RETURN NEW;
        END $fn$""",
    """CREATE TRIGGER trg_project_synthetic_declaration_append_only
        BEFORE INSERT OR UPDATE OR DELETE ON public.project_synthetic_data_declarations
        FOR EACH ROW EXECUTE FUNCTION public.enforce_project_synthetic_declaration_authority()""",
)

DOWNGRADE_STATEMENTS = (
    "DROP TRIGGER IF EXISTS trg_project_synthetic_declaration_append_only "
    "ON public.project_synthetic_data_declarations",
    "DROP FUNCTION IF EXISTS public.enforce_project_synthetic_declaration_authority()",
    "DROP TABLE IF EXISTS public.project_synthetic_data_declarations",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20270101_0001_project_synthetic_mark.py\n\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)

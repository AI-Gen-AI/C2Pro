"""WP14/B2: atomic, audited default grants for an authenticated project creator.

Revision ID: 20261208_0001
Revises: 20261202_0001

Manual S5 grants remain unchanged. The system actor is not a fake human:
creator-default grants have a NULL human grantor and an explicit origin.
An immutable receipt pins the creator to one project and tenant; its insert
issues at most the three existing capabilities, never reviving a revoked row.
The authenticated projects route supplies the creator, not request data.
Historic projects are untouched unless the operator supplies approved evidence.
"""

from alembic import op

revision = "20261208_0001"
down_revision = "20261202_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261208000100_b2_creator_review_grants.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.project_review_grants
    ADD COLUMN grant_origin varchar(24) NOT NULL DEFAULT 'manual',
    ALTER COLUMN granted_by DROP NOT NULL,
    ADD CONSTRAINT ck_prg_origin CHECK (
        (grant_origin = 'manual' AND granted_by IS NOT NULL)
        OR (grant_origin = 'creator_default' AND granted_by IS NULL
            AND grant_reason = 'creator_default'
            AND NOT self_grant_exception AND exception_reason IS NULL)
    )""",
    """CREATE TABLE public.project_review_creator_receipts (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    creator_user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
    source varchar(24) NOT NULL,
    approval_reference text,
    evidence_reference text,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, project_id),
    CONSTRAINT fk_prcr_project FOREIGN KEY (tenant_id, project_id)
        REFERENCES public.projects(tenant_id, id) ON DELETE RESTRICT,
    CHECK (
        (source = 'authenticated_create' AND approval_reference IS NULL AND evidence_reference IS NULL)
        OR (source = 'authorized_backfill'
            AND approval_reference IS NOT NULL AND approval_reference ~
                '^https://github[.]com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-[0-9]+$'
            AND evidence_reference IS NOT NULL AND length(btrim(evidence_reference)) BETWEEN 1 AND 512)
    )
)""",
    'ALTER TABLE public.project_review_creator_receipts ENABLE ROW LEVEL SECURITY',
    'ALTER TABLE public.project_review_creator_receipts FORCE ROW LEVEL SECURITY',
    """CREATE POLICY prcr_select ON public.project_review_creator_receipts FOR SELECT
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)""",
    """CREATE POLICY prcr_insert ON public.project_review_creator_receipts FOR INSERT
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)""",
    """CREATE FUNCTION public.project_review_creator_receipt_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'creator receipts are append-only';
    END IF;
    IF NEW.tenant_id IS DISTINCT FROM NULLIF(current_setting('app.current_tenant', true), '')::uuid
       OR NOT (
           (NEW.source = 'authenticated_create' AND pg_trigger_depth() >= 2
            AND current_setting('app.project_creator_receipt_writer', true) IS NOT DISTINCT FROM 'create'
            AND current_setting('app.project_creator_project_id', true) IS NOT DISTINCT FROM NEW.project_id::text
            AND current_setting('app.project_creator_user_id', true) IS NOT DISTINCT FROM NEW.creator_user_id::text)
           OR (NEW.source = 'authorized_backfill'
               AND current_setting('app.project_creator_receipt_writer', true) IS NOT DISTINCT FROM 'backfill')
       ) THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'creator receipt requires governed creation in its tenant';
    END IF;
    PERFORM 1 FROM public.users u WHERE u.id = NEW.creator_user_id
       AND u.tenant_id = NEW.tenant_id AND u.is_active AND u.role::text IN ('user', 'admin')
       FOR SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'creator must be an active human of the tenant';
    END IF;
    RETURN NEW;
END $fn$""",
    """CREATE TRIGGER trg_project_review_creator_receipt_guard
    BEFORE INSERT OR UPDATE OR DELETE ON public.project_review_creator_receipts
    FOR EACH ROW EXECUTE FUNCTION public.project_review_creator_receipt_guard()""",
    """CREATE FUNCTION public.project_review_grants_guard_b2()
RETURNS trigger
LANGUAGE plpgsql
SECURITY INVOKER
SET search_path = public, pg_temp
AS $fn$
DECLARE
    v_ctx uuid := NULLIF(current_setting('app.current_tenant', true), '')::uuid;
    v_exception jsonb;
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
            MESSAGE = 'project review grants are append-only';
    END IF;
    IF coalesce(current_setting('app.project_review_grants_writer', true), '') <> 'fn'
       AND NOT (TG_OP = 'INSERT'
                AND coalesce(current_setting('app.project_review_grants_writer', true), '') = 'creator'
                AND pg_trigger_depth() >= 2) THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
            MESSAGE = 'project review grants are written only by the governed functions';
    END IF;

    IF TG_OP = 'INSERT' THEN
        IF v_ctx IS DISTINCT FROM NEW.tenant_id THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                MESSAGE = 'a grant must be written inside its own tenant context';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM public.users u
                        WHERE u.id = NEW.user_id AND u.tenant_id = NEW.tenant_id AND u.is_active) THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation',
                MESSAGE = 'the grantee must be an active member of the tenant';
        END IF;
        IF NEW.grant_origin = 'creator_default' THEN
            IF coalesce(current_setting('app.project_review_grants_writer', true), '') <> 'creator'
               OR pg_trigger_depth() < 2
               OR NEW.granted_by IS NOT NULL OR NEW.grant_reason <> 'creator_default'
               OR NEW.self_grant_exception OR NEW.exception_reason IS NOT NULL
               OR NEW.revoked_at IS NOT NULL
               OR NOT EXISTS (
                   SELECT 1 FROM public.project_review_creator_receipts r
                    WHERE r.tenant_id = NEW.tenant_id AND r.project_id = NEW.project_id
                      AND r.creator_user_id = NEW.user_id
               )
               OR EXISTS (
                   SELECT 1 FROM public.project_review_grants g
                    WHERE g.tenant_id = NEW.tenant_id AND g.project_id = NEW.project_id
                      AND g.user_id = NEW.user_id AND g.permission = NEW.permission
               ) THEN
                RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                    MESSAGE = 'invalid or repeated creator default grant';
            END IF;
            RETURN NEW;
        END IF;
        IF NEW.grant_origin <> 'manual'
           OR coalesce(current_setting('app.project_review_grants_writer', true), '') <> 'fn' THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                MESSAGE = 'manual grants require the governed ADMIN writer';
        END IF;
        IF NOT EXISTS (SELECT 1 FROM public.users u
                        WHERE u.id = NEW.granted_by AND u.tenant_id = NEW.tenant_id AND u.is_active
                          AND u.role::text = 'admin') THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                MESSAGE = 'only an active ADMIN of the tenant administers grants';
        END IF;
        IF NEW.granted_by = NEW.user_id THEN
            SELECT t.settings #> '{hitl_project_authorization,single_person_exception}'
              INTO v_exception FROM public.tenants t WHERE t.id = NEW.tenant_id;
            IF NOT (NEW.self_grant_exception
                    AND coalesce(v_exception ->> 'enabled', 'false') = 'true'
                    AND length(btrim(coalesce(v_exception ->> 'reason', ''))) > 0
                    AND length(btrim(coalesce(v_exception ->> 'granted_by', ''))) > 0
                    AND length(btrim(coalesce(v_exception ->> 'granted_at', ''))) > 0) THEN
                RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                    MESSAGE = 'a grant cannot be self-granted without the audited single-person exception';
            END IF;
        ELSIF NEW.self_grant_exception THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation',
                MESSAGE = 'the exception marks only a self-grant';
        END IF;
        IF NEW.revoked_at IS NOT NULL THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'a grant is created active';
        END IF;
        RETURN NEW;
    END IF;

    -- UPDATE: the only legal one is the single revocation of an active grant, by an ADMIN of the same tenant
    IF OLD.revoked_at IS NOT NULL
       OR (NEW.grant_id, NEW.tenant_id, NEW.project_id, NEW.user_id, NEW.permission, NEW.granted_by,
           NEW.granted_at, NEW.grant_reason, NEW.self_grant_exception, NEW.exception_reason, NEW.grant_origin)
          IS DISTINCT FROM
          (OLD.grant_id, OLD.tenant_id, OLD.project_id, OLD.user_id, OLD.permission, OLD.granted_by,
           OLD.granted_at, OLD.grant_reason, OLD.self_grant_exception, OLD.exception_reason, OLD.grant_origin) THEN
        RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
            MESSAGE = 'a grant can only be revoked, once';
    END IF;
    IF v_ctx IS DISTINCT FROM OLD.tenant_id THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
            MESSAGE = 'a grant must be revoked inside its own tenant context';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.users u
                    WHERE u.id = NEW.revoked_by AND u.tenant_id = OLD.tenant_id AND u.is_active
                      AND u.role::text = 'admin') THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
            MESSAGE = 'only an active ADMIN of the tenant revokes grants';
    END IF;
    RETURN NEW;
END
$fn$""",
    'DROP TRIGGER trg_project_review_grants_guard ON public.project_review_grants',
    """CREATE TRIGGER trg_project_review_grants_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.project_review_grants FOR EACH ROW EXECUTE FUNCTION public.project_review_grants_guard_b2()""",
    """CREATE FUNCTION public.project_review_creator_issue_grants()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE v_permission text; v_grant uuid; v_prev text;
BEGIN
    v_prev := current_setting('app.project_review_grants_writer', true);
    PERFORM set_config('app.project_review_grants_writer', 'creator', true);
    FOREACH v_permission IN ARRAY ARRAY['READ_REVIEW', 'REVIEW_FINDING', 'APPROVE_CANDIDATE'] LOOP
        -- A previous manual or automatic grant, active OR revoked, is history
        -- that the default must not replace. The project/receipt is one-time.
        IF EXISTS (SELECT 1 FROM public.project_review_grants g
            WHERE g.tenant_id = NEW.tenant_id AND g.project_id = NEW.project_id
              AND g.user_id = NEW.creator_user_id AND g.permission = v_permission) THEN
            CONTINUE;
        END IF;
        v_grant := gen_random_uuid();
        INSERT INTO public.project_review_grants
            (grant_id, tenant_id, project_id, user_id, permission, granted_by, grant_reason, grant_origin)
        VALUES (v_grant, NEW.tenant_id, NEW.project_id, NEW.creator_user_id, v_permission,
            NULL, 'creator_default', 'creator_default');
        INSERT INTO public.project_events
            (event_id, project_id, tenant_id, event_type, payload, actor, evidence_refs, occurred_at, created_at)
        VALUES (gen_random_uuid(), NEW.project_id, NEW.tenant_id, 'hitl.project_grant_created',
            jsonb_build_object('grant_id', v_grant, 'user_id', NEW.creator_user_id,
                'permission', v_permission, 'granted_by', NULL, 'grant_actor', 'system:project-creator',
                'reason', 'creator_default', 'grant_origin', 'creator_default',
                'self_grant_exception', false, 'exception_reason', NULL,
                'creator_source', NEW.source, 'approval_reference', NEW.approval_reference,
                'evidence_reference', NEW.evidence_reference),
            'system:project-creator', '[]'::jsonb, now() AT TIME ZONE 'utc', now() AT TIME ZONE 'utc');
    END LOOP;
    PERFORM set_config('app.project_review_grants_writer', coalesce(v_prev, ''), true);
    RETURN NEW;
END $fn$""",
    """CREATE TRIGGER trg_project_review_creator_issue_grants AFTER INSERT
    ON public.project_review_creator_receipts FOR EACH ROW
    EXECUTE FUNCTION public.project_review_creator_issue_grants()""",
    """CREATE FUNCTION public.project_review_creator_on_project_insert()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE v_creator uuid; v_prev text;
BEGIN
    -- Server-side transaction pin, bound to this exact newly generated UUID.
    -- Copied metadata, imports, service and viewer accounts cannot opt in.
    IF current_setting('app.project_creator_project_id', true) IS DISTINCT FROM NEW.id::text THEN
        RETURN NEW;
    END IF;
    v_creator := NULLIF(current_setting('app.project_creator_user_id', true), '')::uuid;
    IF v_creator IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'authenticated project creator required';
    END IF;
    v_prev := current_setting('app.project_creator_receipt_writer', true);
    PERFORM set_config('app.project_creator_receipt_writer', 'create', true);
    INSERT INTO public.project_review_creator_receipts(tenant_id, project_id, creator_user_id, source)
    VALUES (NEW.tenant_id, NEW.id, v_creator, 'authenticated_create');
    PERFORM set_config('app.project_creator_receipt_writer', coalesce(v_prev, ''), true);
    RETURN NEW;
END $fn$""",
    """CREATE TRIGGER trg_project_review_creator_on_project_insert AFTER INSERT ON public.projects
    FOR EACH ROW EXECUTE FUNCTION public.project_review_creator_on_project_insert()""",
    """CREATE FUNCTION public.project_review_creator_backfill(
    p_tenant uuid, p_project uuid, p_creator uuid, p_approval text, p_evidence text)
RETURNS integer LANGUAGE plpgsql SECURITY INVOKER
SET search_path = pg_catalog, public, pg_temp AS $fn$
DECLARE v_existing uuid; v_prev text; v_count integer;
BEGIN
    -- Owner/operator-only, never an HTTP endpoint. Explicit approved evidence
    -- is required; the function cannot independently verify an external issue.
    IF p_tenant IS DISTINCT FROM NULLIF(current_setting('app.current_tenant', true), '')::uuid
       OR p_approval IS NULL OR p_approval !~
           '^https://github[.]com/AI-Gen-AI/C2Pro/issues/1342#issuecomment-[0-9]+$'
       OR p_evidence IS NULL OR length(btrim(p_evidence)) NOT BETWEEN 1 AND 512 THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'explicit tenant and approved creator evidence required';
    END IF;
    PERFORM 1 FROM public.projects
     WHERE tenant_id = p_tenant AND id = p_project FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'project or creator evidence mismatch';
    END IF;
    SELECT creator_user_id INTO v_existing FROM public.project_review_creator_receipts
     WHERE tenant_id = p_tenant AND project_id = p_project;
    IF FOUND THEN
        IF v_existing IS DISTINCT FROM p_creator THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'creator receipt cannot be reassigned';
        END IF;
        RETURN 0;
    END IF;
    v_prev := current_setting('app.project_creator_receipt_writer', true);
    PERFORM set_config('app.project_creator_receipt_writer', 'backfill', true);
    INSERT INTO public.project_review_creator_receipts
        (tenant_id, project_id, creator_user_id, source, approval_reference, evidence_reference)
    VALUES (p_tenant, p_project, p_creator, 'authorized_backfill', p_approval, p_evidence);
    PERFORM set_config('app.project_creator_receipt_writer', coalesce(v_prev, ''), true);
    SELECT count(*) INTO v_count FROM public.project_review_grants
     WHERE tenant_id = p_tenant AND project_id = p_project AND user_id = p_creator
       AND grant_origin = 'creator_default';
    RETURN v_count;
END $fn$""",
    'REVOKE ALL ON TABLE public.project_review_creator_receipts FROM PUBLIC',
    'REVOKE ALL ON FUNCTION public.project_review_creator_receipt_guard() FROM PUBLIC',
    'REVOKE ALL ON FUNCTION public.project_review_grants_guard_b2() FROM PUBLIC',
    'REVOKE ALL ON FUNCTION public.project_review_creator_issue_grants() FROM PUBLIC',
    'REVOKE ALL ON FUNCTION public.project_review_creator_on_project_insert() FROM PUBLIC',
    'REVOKE ALL ON FUNCTION public.project_review_creator_backfill(uuid, uuid, uuid, text, text) FROM PUBLIC',
    """DO $do$ DECLARE v_role text; BEGIN
    FOREACH v_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = v_role) THEN
            EXECUTE 'REVOKE ALL ON TABLE public.project_review_creator_receipts FROM ' || quote_ident(v_role);
            EXECUTE 'REVOKE ALL ON FUNCTION public.project_review_creator_receipt_guard() FROM ' || quote_ident(v_role);
            EXECUTE 'REVOKE ALL ON FUNCTION public.project_review_grants_guard_b2() FROM ' || quote_ident(v_role);
            EXECUTE 'REVOKE ALL ON FUNCTION public.project_review_creator_issue_grants() FROM ' || quote_ident(v_role);
            EXECUTE 'REVOKE ALL ON FUNCTION public.project_review_creator_on_project_insert() FROM ' || quote_ident(v_role);
            EXECUTE 'REVOKE ALL ON FUNCTION public.project_review_creator_backfill(uuid, uuid, uuid, text, text) FROM ' || quote_ident(v_role);
        END IF;
    END LOOP;
END $do$""",
)

DOWNGRADE_STATEMENTS = (
    """DO $do$ BEGIN
    PERFORM set_config('row_security', 'off', true);
    IF EXISTS (SELECT 1 FROM public.project_review_creator_receipts)
       OR EXISTS (SELECT 1 FROM public.project_review_grants WHERE grant_origin = 'creator_default') THEN
        RAISE EXCEPTION 'Cannot downgrade B2 with creator grant history';
    END IF;
END $do$""",
    'DROP TRIGGER trg_project_review_creator_on_project_insert ON public.projects',
    'DROP FUNCTION public.project_review_creator_on_project_insert()',
    'DROP FUNCTION public.project_review_creator_backfill(uuid, uuid, uuid, text, text)',
    'DROP TRIGGER trg_project_review_creator_issue_grants ON public.project_review_creator_receipts',
    'DROP FUNCTION public.project_review_creator_issue_grants()',
    'DROP TRIGGER trg_project_review_grants_guard ON public.project_review_grants',
    'DROP FUNCTION public.project_review_grants_guard_b2()',
    'CREATE TRIGGER trg_project_review_grants_guard BEFORE INSERT OR UPDATE OR DELETE ON public.project_review_grants FOR EACH ROW EXECUTE FUNCTION public.project_review_grants_guard()',
    'DROP TABLE public.project_review_creator_receipts',
    'DROP FUNCTION public.project_review_creator_receipt_guard()',
    'ALTER TABLE public.project_review_grants DROP CONSTRAINT ck_prg_origin, DROP COLUMN grant_origin, ALTER COLUMN granted_by SET NOT NULL',
)

def supabase_sql() -> str:
    return "-- Mirror of 20261208_0001_b2_creator_review_grants.py\n" + "\n".join(
        statement + ";\n" for statement in UPGRADE_STATEMENTS
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    for statement in DOWNGRADE_STATEMENTS:
        op.execute(statement)

-- Mirror of apps/api/alembic/versions/20261225_0002_document_ai_egress.py

CREATE TABLE public.project_ai_admin_assignments (
        tenant_id uuid NOT NULL,
        project_id uuid NOT NULL,
        user_id uuid NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
        PRIMARY KEY (tenant_id,project_id,user_id),
        FOREIGN KEY (tenant_id,project_id) REFERENCES public.projects(tenant_id,id) ON DELETE RESTRICT
    );

CREATE TABLE public.project_ai_customer_authorizations (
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
    );

CREATE TABLE public.project_ai_authorization_events (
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
    );

REVOKE ALL ON public.project_ai_admin_assignments FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.project_ai_admin_assignments FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.project_ai_admin_assignments FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.project_ai_admin_assignments ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.project_ai_admin_assignments FORCE ROW LEVEL SECURITY;

CREATE POLICY project_ai_admin_assignments_tenant_isolation ON public.project_ai_admin_assignments USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

REVOKE ALL ON public.project_ai_customer_authorizations FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.project_ai_customer_authorizations FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.project_ai_customer_authorizations FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.project_ai_customer_authorizations ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.project_ai_customer_authorizations FORCE ROW LEVEL SECURITY;

CREATE POLICY project_ai_customer_authorizations_tenant_isolation ON public.project_ai_customer_authorizations FOR SELECT USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

REVOKE ALL ON public.project_ai_authorization_events FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.project_ai_authorization_events FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.project_ai_authorization_events FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.project_ai_authorization_events ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.project_ai_authorization_events FORCE ROW LEVEL SECURITY;

CREATE POLICY project_ai_authorization_events_tenant_isolation ON public.project_ai_authorization_events USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

CREATE FUNCTION public.fence_project_ai_customer_evidence() RETURNS trigger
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
    END $fn$;

CREATE TRIGGER trg_project_ai_customer_evidence_fence
       BEFORE INSERT OR UPDATE OR DELETE ON public.project_ai_customer_authorizations
       FOR EACH ROW EXECUTE FUNCTION public.fence_project_ai_customer_evidence();

CREATE FUNCTION public.enforce_project_ai_event_authority() RETURNS trigger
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
    END $fn$;

CREATE TRIGGER trg_project_ai_authorization_append_only
       BEFORE INSERT OR UPDATE OR DELETE ON public.project_ai_authorization_events
       FOR EACH ROW EXECUTE FUNCTION public.enforce_project_ai_event_authority();

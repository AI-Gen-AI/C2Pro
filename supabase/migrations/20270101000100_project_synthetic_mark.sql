-- Mirror of 20270101_0001_project_synthetic_mark.py

CREATE TABLE public.project_synthetic_data_declarations (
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
    );

REVOKE ALL ON public.project_synthetic_data_declarations FROM PUBLIC;

DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.project_synthetic_data_declarations FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.project_synthetic_data_declarations FROM authenticated;
        END IF;
    END $$;

ALTER TABLE public.project_synthetic_data_declarations ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.project_synthetic_data_declarations FORCE ROW LEVEL SECURITY;

CREATE POLICY project_synthetic_data_declarations_tenant_isolation
        ON public.project_synthetic_data_declarations
        USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
        WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

CREATE FUNCTION public.enforce_project_synthetic_declaration_authority() RETURNS trigger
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
        END $fn$;

CREATE TRIGGER trg_project_synthetic_declaration_append_only
        BEFORE INSERT OR UPDATE OR DELETE ON public.project_synthetic_data_declarations
        FOR EACH ROW EXECUTE FUNCTION public.enforce_project_synthetic_declaration_authority();

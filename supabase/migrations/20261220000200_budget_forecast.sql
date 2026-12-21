-- Mirror of 20261220_0002_budget_forecast.py
CREATE TABLE public.budget_forecast_sources (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    role text NOT NULL CHECK (role IN ('contracted', 'forecast')),
    document_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    filename text NOT NULL CHECK (length(btrim(filename)) > 0),
    source_format text NOT NULL CHECK (source_format IN ('xlsx', 'bc3')),
    selected_by uuid NOT NULL,
    selected_at timestamptz NOT NULL DEFAULT now(),
    exclusions jsonb NOT NULL DEFAULT '[]'::jsonb CHECK (jsonb_typeof(exclusions) = 'array'),
    PRIMARY KEY (tenant_id, project_id, role),
    UNIQUE (tenant_id, project_id, role, revision_id),
    FOREIGN KEY (revision_id, document_id, project_id, tenant_id)
        REFERENCES public.document_revisions (revision_id, document_id, project_id, tenant_id)
        ON DELETE CASCADE
);

CREATE TABLE public.budget_forecast_lines (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    role text NOT NULL,
    revision_id uuid NOT NULL,
    item_code text NOT NULL CHECK (length(item_code) BETWEEN 1 AND 160 AND item_code = btrim(item_code)),
    description text CHECK (length(description) <= 2000),
    amount numeric(24, 6) NOT NULL CHECK (amount <> 'NaN'::numeric),
    currency varchar(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    sheet text,
    cell text,
    locator text NOT NULL CHECK (length(btrim(locator)) > 0),
    CHECK ((sheet IS NULL) = (cell IS NULL)),
    CHECK (cell IS NULL OR cell ~ '^[A-Z]{1,3}[1-9][0-9]{0,6}$'),
    PRIMARY KEY (tenant_id, project_id, role, item_code),
    FOREIGN KEY (tenant_id, project_id, role, revision_id)
        REFERENCES public.budget_forecast_sources (tenant_id, project_id, role, revision_id)
        ON DELETE CASCADE
);

CREATE TABLE public.budget_forecast_bc3_lines (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    document_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    blob_hash text NOT NULL CHECK (blob_hash ~ '^[0-9a-f]{64}$'),
    item_code text NOT NULL CHECK (length(item_code) BETWEEN 1 AND 160 AND item_code = btrim(item_code)),
    description text CHECK (length(description) <= 2000),
    amount numeric(24, 6) NOT NULL CHECK (amount <> 'NaN'::numeric),
    currency varchar(3) NOT NULL CHECK (currency ~ '^[A-Z]{3}$'),
    locator text NOT NULL CHECK (length(btrim(locator)) > 0),
    PRIMARY KEY (tenant_id, project_id, document_id, revision_id, item_code),
    FOREIGN KEY (revision_id, document_id, project_id, tenant_id)
        REFERENCES public.document_revisions (revision_id, document_id, project_id, tenant_id)
        ON DELETE CASCADE
);

CREATE INDEX ix_budget_forecast_sources_revision_scope ON public.budget_forecast_sources (revision_id, document_id, project_id, tenant_id);

REVOKE ALL ON public.budget_forecast_sources FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.budget_forecast_sources FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.budget_forecast_sources FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.budget_forecast_sources ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.budget_forecast_sources FORCE ROW LEVEL SECURITY;

CREATE POLICY budget_forecast_sources_tenant_isolation ON public.budget_forecast_sources USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

REVOKE ALL ON public.budget_forecast_lines FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.budget_forecast_lines FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.budget_forecast_lines FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.budget_forecast_lines ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.budget_forecast_lines FORCE ROW LEVEL SECURITY;

CREATE POLICY budget_forecast_lines_tenant_isolation ON public.budget_forecast_lines USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

REVOKE ALL ON public.budget_forecast_bc3_lines FROM PUBLIC;

DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.budget_forecast_bc3_lines FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.budget_forecast_bc3_lines FROM authenticated;
                END IF;
            END $$;

ALTER TABLE public.budget_forecast_bc3_lines ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.budget_forecast_bc3_lines FORCE ROW LEVEL SECURITY;

CREATE POLICY budget_forecast_bc3_lines_tenant_isolation ON public.budget_forecast_bc3_lines USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid) WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

-- Mirror of 20261223_0004_procurement_status_history.py
CREATE TABLE public.procurement_package_status_history (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    status text NOT NULL CHECK (status IN ('pending_offers','in_offers','awarded','order_issued',
                                           'in_fabrication','in_transit','received_on_site')),
    effective_on date NOT NULL,
    recorded_at timestamptz NOT NULL,
    actor_id uuid NOT NULL,
    CONSTRAINT ck_procurement_status_effective_date
        CHECK (effective_on <= (recorded_at AT TIME ZONE 'UTC')::date),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE
);

CREATE INDEX ix_procurement_package_status_cutoff ON public.procurement_package_status_history
    (tenant_id, project_id, package_id, effective_on DESC, recorded_at DESC, id DESC);

REVOKE ALL ON public.procurement_package_status_history FROM PUBLIC;

DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.procurement_package_status_history FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.procurement_package_status_history FROM authenticated;
        END IF;
    END $$;

ALTER TABLE public.procurement_package_status_history ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.procurement_package_status_history FORCE ROW LEVEL SECURITY;

CREATE POLICY procurement_package_status_read ON public.procurement_package_status_history
    FOR SELECT USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

CREATE POLICY procurement_package_status_insert ON public.procurement_package_status_history
    FOR INSERT WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

CREATE FUNCTION public.procurement_package_status_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        -- A user can change tenants later. Preserve their stable principal without a tenant-bound user FK.
        IF NOT EXISTS (SELECT 1 FROM public.users AS u WHERE u.id = NEW.actor_id
            AND u.tenant_id = NEW.tenant_id AND u.is_active AND u.role::text IN ('admin','user')) THEN
            RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege',
                MESSAGE = 'Recording a purchase package milestone requires an active human editor of the tenant';
        END IF;
        NEW.recorded_at := clock_timestamp();
        RETURN NEW;
    END IF;
    IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 AND NOT EXISTS (
        SELECT 1 FROM public.procurement_packages AS p
        WHERE (p.tenant_id, p.project_id, p.id) = (OLD.tenant_id, OLD.project_id, OLD.package_id)
    ) THEN
        RETURN OLD;
    END IF;
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation', MESSAGE = 'Purchase package status history is append-only';
END
$fn$;

CREATE TRIGGER trg_procurement_package_status_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.procurement_package_status_history FOR EACH ROW EXECUTE FUNCTION public.procurement_package_status_guard();

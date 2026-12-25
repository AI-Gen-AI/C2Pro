-- Mirror of 20261223_0003_procurement_components.py
ALTER TABLE public.procurement_packages ADD COLUMN incoterm_code text,
    ADD COLUMN incoterm_place text,
    ADD CONSTRAINT ck_procurement_package_incoterm CHECK (
        (incoterm_code IS NULL AND incoterm_place IS NULL) OR
        (incoterm_code IS NOT NULL AND incoterm_place IS NOT NULL
         AND incoterm_code IN ('EXW','FCA','CPT','CIP','DAP','DPU','DDP','FAS','FOB','CFR','CIF')
         AND length(btrim(incoterm_place)) BETWEEN 1 AND 255 AND incoterm_place = btrim(incoterm_place))
    );

CREATE TABLE public.procurement_package_components (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    reference text NOT NULL CHECK (reference = btrim(reference) AND length(reference) BETWEEN 1 AND 80),
    name text NOT NULL CHECK (name = btrim(name) AND length(name) BETWEEN 1 AND 255),
    strategy text NOT NULL CHECK (strategy IN ('own_supply','subcontract_with_supply','subcontract_installation_only')),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE,
    CONSTRAINT uq_procurement_component_reference UNIQUE (tenant_id, project_id, package_id, reference)
);

REVOKE ALL ON public.procurement_package_components FROM PUBLIC;

DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.procurement_package_components FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.procurement_package_components FROM authenticated;
        END IF;
    END $$;

ALTER TABLE public.procurement_package_components ENABLE ROW LEVEL SECURITY;

ALTER TABLE public.procurement_package_components FORCE ROW LEVEL SECURITY;

CREATE POLICY procurement_package_components_tenant_isolation ON public.procurement_package_components
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid);

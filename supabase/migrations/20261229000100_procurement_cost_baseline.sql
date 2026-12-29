-- Mirror of 20261229_0001_procurement_cost_baseline.py
ALTER TABLE public.budget_forecast_sources
    DROP CONSTRAINT budget_forecast_sources_role_check,
    ADD CONSTRAINT budget_forecast_sources_role_check
        CHECK (role IN ('contracted', 'forecast', 'cost_baseline'));

ALTER TABLE public.procurement_package_budget_lines
    DROP CONSTRAINT procurement_package_budget_lines_role_check,
    ADD CONSTRAINT procurement_package_budget_lines_role_check
        CHECK (role IN ('contracted', 'cost_baseline'));

ALTER TABLE public.procurement_package_budget_lines
    ADD COLUMN parent_budget_line_id uuid;

ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT uq_procurement_package_budget_line_identity
        UNIQUE (tenant_id, project_id, package_id, id);

ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT fk_procurement_package_budget_line_parent
        FOREIGN KEY (tenant_id, project_id, package_id, parent_budget_line_id)
        REFERENCES public.procurement_package_budget_lines (tenant_id, project_id, package_id, id)
        ON DELETE RESTRICT;

ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT ck_procurement_package_budget_line_parent
        CHECK ((role = 'contracted' AND parent_budget_line_id IS NULL) OR role = 'cost_baseline');

ALTER TABLE public.procurement_package_budget_lines
    ADD CONSTRAINT ck_procurement_package_budget_line_parent_not_self
        CHECK (parent_budget_line_id IS NULL OR parent_budget_line_id <> id);

CREATE INDEX ix_procurement_package_budget_lines_parent
    ON public.procurement_package_budget_lines (tenant_id, project_id, package_id, parent_budget_line_id)
    WHERE parent_budget_line_id IS NOT NULL;

COMMENT ON COLUMN public.procurement_package_budget_lines.parent_budget_line_id IS
    'Partida contratada de la que cuelga esta linea de coste; NULL en el contratado y en el coste sin partida';

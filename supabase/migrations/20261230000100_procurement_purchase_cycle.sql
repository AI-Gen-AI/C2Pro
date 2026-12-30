-- Mirror of 20261230_0001_procurement_purchase_cycle.py
ALTER TABLE public.projects
    ADD COLUMN purchase_cycle_days integer NOT NULL DEFAULT 15;

ALTER TABLE public.projects
    ADD CONSTRAINT ck_projects_purchase_cycle_days
        CHECK (purchase_cycle_days >= 0);

ALTER TABLE public.procurement_packages
    ADD COLUMN purchase_cycle_days integer;

ALTER TABLE public.procurement_packages
    ADD CONSTRAINT ck_procurement_packages_purchase_cycle_days
        CHECK (purchase_cycle_days IS NULL OR purchase_cycle_days >= 0);

COMMENT ON COLUMN public.projects.purchase_cycle_days IS
    'Ciclo de compra de D4 en días: lo que va desde adjudicar hasta que el pedido sale';

COMMENT ON COLUMN public.procurement_packages.purchase_cycle_days IS
    'Override del ciclo de compra del proyecto; NULL usa el del proyecto';

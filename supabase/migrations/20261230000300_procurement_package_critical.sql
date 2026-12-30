-- Mirror of 20261230_0003_procurement_package_critical.py
ALTER TABLE public.procurement_packages
    ADD COLUMN critical boolean NOT NULL DEFAULT false;

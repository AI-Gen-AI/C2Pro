-- Mirror of 20261230_0003_status_effective_on_madrid.py
ALTER TABLE public.procurement_package_status_history
    DROP CONSTRAINT IF EXISTS ck_procurement_status_effective_date;

ALTER TABLE public.procurement_package_status_history
    ADD CONSTRAINT ck_procurement_status_effective_date
        CHECK (effective_on <= ((recorded_at AT TIME ZONE 'Europe/Madrid')::date));

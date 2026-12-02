-- Mirror of 20261202_0001_n4_blocked_detail.py
ALTER TABLE public.n4_extraction_windows ADD COLUMN blocked_detail varchar(256) NULL;

ALTER TABLE public.n4_extraction_windows ADD CONSTRAINT ck_n4_blocked_detail CHECK (blocked_detail IS NULL OR (blocked_reason IS NOT DISTINCT FROM 'INVALID_PROVIDER_ENVELOPE' AND length(btrim(blocked_detail)) > 0));

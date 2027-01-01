-- Mirror of 20270101_0001_n4_budget_rollovers.py
CREATE TABLE public.n4_budget_rollovers (
    tenant_id uuid NOT NULL,
    period_key varchar(16) NOT NULL,
    source_period varchar(16) NOT NULL,
    copied integer NOT NULL DEFAULT 0,
    provisioned_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, period_key),
    CONSTRAINT ck_n4_budget_rollovers_period CHECK (length(btrim(period_key)) > 0),
    CONSTRAINT ck_n4_budget_rollovers_source CHECK (length(btrim(source_period)) > 0),
    CONSTRAINT ck_n4_budget_rollovers_copied CHECK (copied >= 0)
);

COMMENT ON TABLE public.n4_budget_rollovers IS
    'Periodos de presupuesto N4 ya provisionados: evita recrear un tope que se borró a propósito';

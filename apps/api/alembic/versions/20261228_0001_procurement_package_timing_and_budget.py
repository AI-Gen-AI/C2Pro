"""Timing, amount and approved budget lines for purchasing packages (C2 a-b)."""

from alembic import op

revision = "20261228_0001"
down_revision = "20261227_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261228000100_procurement_package_timing_and_budget.sql"

UPGRADE_STATEMENTS = (
    """ALTER TABLE public.procurement_packages
    ADD COLUMN required_on_site date,
    ADD COLUMN need_activity_key text CHECK (need_activity_key IS NULL OR
        (need_activity_key = btrim(need_activity_key) AND length(need_activity_key) BETWEEN 1 AND 160)),
    ADD COLUMN need_activity_locator text CHECK (need_activity_locator IS NULL OR
        (need_activity_locator = btrim(need_activity_locator) AND length(need_activity_locator) BETWEEN 1 AND 255)),
    ADD COLUMN need_activity_link_event_id uuid,
    ADD COLUMN amount numeric(18, 2) CHECK (amount IS NULL OR amount >= 0),
    ADD COLUMN amount_currency varchar(3) NOT NULL DEFAULT 'EUR' CHECK (amount_currency ~ '^[A-Z]{3}$'),
    -- Evidencia del orden del recorrido (Route.order_evidence): ambos campos o ninguno.
    ADD COLUMN route_order_evidence_origin text CHECK (route_order_evidence_origin IS NULL OR
        route_order_evidence_origin IN ('approved_source','user_confirmed','supplier_confirmed','c2pro_estimate')),
    ADD COLUMN route_order_evidence_ref text CHECK (route_order_evidence_ref IS NULL OR
        (route_order_evidence_ref = btrim(route_order_evidence_ref) AND length(route_order_evidence_ref) BETWEEN 1 AND 255)),
    ADD COLUMN timing_confirmed_at timestamptz,
    ADD COLUMN timing_confirmed_by uuid,
    ADD COLUMN timing_version integer NOT NULL DEFAULT 1 CHECK (timing_version > 0),
    ADD CONSTRAINT ck_procurement_package_timing_confirmation
        CHECK ((timing_confirmed_at IS NULL) = (timing_confirmed_by IS NULL)),
    ADD CONSTRAINT ck_procurement_package_route_order_evidence
        CHECK ((route_order_evidence_origin IS NULL) = (route_order_evidence_ref IS NULL))""",
    """CREATE TABLE public.procurement_package_route_steps (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    stage text NOT NULL CHECK (stage IN ('fabrication','transport','inspection_or_fat','customs')),
    calendar_days integer NOT NULL CHECK (calendar_days >= 0),
    -- Origen de la evidencia, con los cuatro valores de ProcurementTimingOrigin:
    -- aprobado por la fuente, confirmado por el usuario, confirmado por el proveedor
    -- (ADR-037 D4) y estimado por C2Pro.
    evidence_origin text NOT NULL CHECK (evidence_origin IN
        ('approved_source','user_confirmed','supplier_confirmed','c2pro_estimate')),
    evidence_ref text NOT NULL CHECK (evidence_ref = btrim(evidence_ref) AND length(evidence_ref) BETWEEN 1 AND 255),
    -- NULL es orden desconocido y el array vacio es un caso legitimo: significa que la
    -- etapa puede arrancar en adjudicacion (RouteStep.predecessors = ()).
    predecessors text[] CHECK (predecessors IS NULL OR cardinality(predecessors) BETWEEN 0 AND 4),
    recorded_at timestamptz NOT NULL DEFAULT now(),
    recorded_by uuid NOT NULL,
    CONSTRAINT uq_procurement_package_route_stage UNIQUE (tenant_id, project_id, package_id, stage),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE
)""",
    """CREATE TABLE public.procurement_package_budget_lines (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    role text NOT NULL DEFAULT 'contracted' CHECK (role = 'contracted'),
    item_code text NOT NULL CHECK (item_code = btrim(item_code) AND length(item_code) BETWEEN 1 AND 160),
    created_at timestamptz NOT NULL DEFAULT now(),
    created_by uuid NOT NULL,
    CONSTRAINT uq_procurement_package_budget_line UNIQUE (tenant_id, project_id, package_id, role, item_code),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, project_id, role, item_code)
        REFERENCES public.budget_forecast_lines (tenant_id, project_id, role, item_code) ON DELETE RESTRICT
)""",
    """CREATE INDEX ix_procurement_package_budget_lines_partida
    ON public.procurement_package_budget_lines (tenant_id, project_id, role, item_code)""",
    "REVOKE ALL ON public.procurement_package_route_steps FROM PUBLIC",
    "REVOKE ALL ON public.procurement_package_budget_lines FROM PUBLIC",
    """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.procurement_package_route_steps FROM anon;
            REVOKE ALL ON public.procurement_package_budget_lines FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.procurement_package_route_steps FROM authenticated;
            REVOKE ALL ON public.procurement_package_budget_lines FROM authenticated;
        END IF;
    END $$""",
    "ALTER TABLE public.procurement_package_route_steps ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.procurement_package_route_steps FORCE ROW LEVEL SECURITY",
    "ALTER TABLE public.procurement_package_budget_lines ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.procurement_package_budget_lines FORCE ROW LEVEL SECURITY",
    """
CREATE POLICY procurement_package_route_steps_tenant_isolation ON public.procurement_package_route_steps
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
""",
    """
CREATE POLICY procurement_package_budget_lines_tenant_isolation ON public.procurement_package_budget_lines
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261228_0001_procurement_package_timing_and_budget.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (
            SELECT 1 FROM public.procurement_packages
            WHERE required_on_site IS NOT NULL OR amount IS NOT NULL OR timing_confirmed_at IS NOT NULL
               OR route_order_evidence_origin IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'Cannot downgrade after package timing or amount is recorded';
        END IF;
        IF EXISTS (SELECT 1 FROM public.procurement_package_route_steps) THEN
            RAISE EXCEPTION 'Cannot downgrade after package route steps are recorded';
        END IF;
        IF EXISTS (SELECT 1 FROM public.procurement_package_budget_lines) THEN
            RAISE EXCEPTION 'Cannot downgrade after packages are linked to approved budget lines';
        END IF;
    END $do$""")
    op.execute("DROP TABLE public.procurement_package_budget_lines")
    op.execute("DROP TABLE public.procurement_package_route_steps")
    op.execute("""ALTER TABLE public.procurement_packages
        DROP CONSTRAINT ck_procurement_package_timing_confirmation,
        DROP CONSTRAINT ck_procurement_package_route_order_evidence,
        DROP COLUMN required_on_site,
        DROP COLUMN need_activity_key,
        DROP COLUMN need_activity_locator,
        DROP COLUMN need_activity_link_event_id,
        DROP COLUMN amount,
        DROP COLUMN amount_currency,
        DROP COLUMN route_order_evidence_origin,
        DROP COLUMN route_order_evidence_ref,
        DROP COLUMN timing_confirmed_at,
        DROP COLUMN timing_confirmed_by,
        DROP COLUMN timing_version""")

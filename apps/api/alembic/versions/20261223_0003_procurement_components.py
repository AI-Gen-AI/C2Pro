"""Component sourcing and explicit Incoterms 2020 terms for approved node-linked packages."""

from alembic import op

revision = "20261223_0003"
down_revision = "20261223_0002"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261223000300_procurement_components.sql"
UPGRADE_STATEMENTS = (
    """
ALTER TABLE public.procurement_packages ADD COLUMN incoterm_code text,
    ADD COLUMN incoterm_place text,
    ADD CONSTRAINT ck_procurement_package_incoterm CHECK (
        (incoterm_code IS NULL AND incoterm_place IS NULL) OR
        (incoterm_code IS NOT NULL AND incoterm_place IS NOT NULL
         AND incoterm_code IN ('EXW','FCA','CPT','CIP','DAP','DPU','DDP','FAS','FOB','CFR','CIF')
         AND length(btrim(incoterm_place)) BETWEEN 1 AND 255 AND incoterm_place = btrim(incoterm_place))
    )
""",
    """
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
)
""",
    "REVOKE ALL ON public.procurement_package_components FROM PUBLIC",
    """DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.procurement_package_components FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.procurement_package_components FROM authenticated;
        END IF;
    END $$""",
    "ALTER TABLE public.procurement_package_components ENABLE ROW LEVEL SECURITY",
    "ALTER TABLE public.procurement_package_components FORCE ROW LEVEL SECURITY",
    """
CREATE POLICY procurement_package_components_tenant_isolation ON public.procurement_package_components
    USING (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
    WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid)
""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261223_0003_procurement_components.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS) + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.procurement_package_components)
           OR EXISTS (SELECT 1 FROM public.procurement_packages WHERE incoterm_code IS NOT NULL) THEN
            RAISE EXCEPTION 'Cannot downgrade after component or Incoterm data are saved';
        END IF;
    END $do$""")
    op.execute("DROP TABLE public.procurement_package_components")
    op.execute("ALTER TABLE public.procurement_packages DROP COLUMN incoterm_code, DROP COLUMN incoterm_place")

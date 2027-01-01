"""A purchase package can cover several approved WBS nodes (ADR-037 D2, several nodes per package)."""

from alembic import op

revision = "20261230_0001"
down_revision = "20261225_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261230000100_procurement_package_wbs_nodes.sql"
_TABLE = "procurement_package_wbs_nodes"
_TENANT = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"

UPGRADE_STATEMENTS = (
    """
CREATE TABLE public.procurement_package_wbs_nodes (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    wbs_node_id uuid NOT NULL,
    linked_baseline_id uuid NOT NULL,
    position integer NOT NULL CHECK (position BETWEEN 1 AND 1000),
    linked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (package_id, wbs_node_id),
    UNIQUE (package_id, position),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, project_id, wbs_node_id)
        REFERENCES public.wbs_nodes (tenant_id, project_id, id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (linked_baseline_id, wbs_node_id)
        REFERENCES public.wbs_baseline_nodes (baseline_id, node_id) DEFERRABLE INITIALLY DEFERRED
)
""",
    (
        "CREATE INDEX ix_procurement_package_wbs_nodes_node "
        "ON public.procurement_package_wbs_nodes (tenant_id, project_id, wbs_node_id)"
    ),
    f"REVOKE ALL ON public.{_TABLE} FROM PUBLIC",
    f"""DO $$ BEGIN
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
            REVOKE ALL ON public.{_TABLE} FROM anon;
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
            REVOKE ALL ON public.{_TABLE} FROM authenticated;
        END IF;
    END $$""",
    """
INSERT INTO public.procurement_package_wbs_nodes
    (tenant_id, project_id, package_id, wbs_node_id, linked_baseline_id, position)
SELECT p.tenant_id, p.project_id, p.id, p.wbs_node_id, p.linked_baseline_id, 1
  FROM public.procurement_packages p
ON CONFLICT (package_id, wbs_node_id) DO NOTHING
""",
    # The backfill fires the deferred foreign keys; PostgreSQL refuses the ALTER below while
    # those events are still pending, so they are checked now and the default restored after.
    "SET CONSTRAINTS ALL IMMEDIATE",
    "SET CONSTRAINTS ALL DEFERRED",
    f"ALTER TABLE public.{_TABLE} ENABLE ROW LEVEL SECURITY",
    f"ALTER TABLE public.{_TABLE} FORCE ROW LEVEL SECURITY",
    (
        f"CREATE POLICY {_TABLE}_tenant_isolation ON public.{_TABLE} "
        f"USING ({_TENANT}) WITH CHECK ({_TENANT})"
    ),
    """
CREATE FUNCTION public.procurement_package_wbs_node_validate() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
DECLARE package_baseline uuid; approved_baseline uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.tenant_id, NEW.project_id, NEW.package_id) IS DISTINCT FROM
        (OLD.tenant_id, OLD.project_id, OLD.package_id) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PACKAGE_SCOPE_IMMUTABLE';
    END IF;
    PERFORM 1 FROM public.projects WHERE tenant_id = NEW.tenant_id AND id = NEW.project_id FOR KEY SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PROJECT_REQUIRED';
    END IF;
    SELECT p.linked_baseline_id INTO package_baseline FROM public.procurement_packages p
     WHERE p.tenant_id = NEW.tenant_id AND p.project_id = NEW.project_id AND p.id = NEW.package_id;
    IF package_baseline IS NULL THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PACKAGE_REQUIRED';
    END IF;
    IF NEW.position > 1 THEN
        SELECT b.id INTO approved_baseline FROM public.wbs_baselines b
         WHERE b.tenant_id = NEW.tenant_id AND b.project_id = NEW.project_id
         ORDER BY b.baseline_no DESC LIMIT 1;
        IF approved_baseline IS NULL THEN
            RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_APPROVED_WBS_NODE_REQUIRED';
        END IF;
        package_baseline := approved_baseline;
    END IF;
    IF NOT EXISTS (
        SELECT 1 FROM public.wbs_baseline_nodes n
         WHERE n.baseline_id = package_baseline AND n.node_id = NEW.wbs_node_id
           AND n.tenant_id = NEW.tenant_id AND n.project_id = NEW.project_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_APPROVED_WBS_NODE_REQUIRED';
    END IF;
    NEW.linked_baseline_id := package_baseline;
    RETURN NEW;
END
$fn$
""",
    """
CREATE FUNCTION public.procurement_package_sync_primary_wbs_node() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO public.procurement_package_wbs_nodes
            (tenant_id, project_id, package_id, wbs_node_id, linked_baseline_id, position)
        VALUES (NEW.tenant_id, NEW.project_id, NEW.id, NEW.wbs_node_id, NEW.linked_baseline_id, 1)
        ON CONFLICT (package_id, wbs_node_id) DO UPDATE
            SET position = 1, linked_baseline_id = EXCLUDED.linked_baseline_id;
        RETURN NULL;
    END IF;
    IF NEW.wbs_node_id IS NOT DISTINCT FROM OLD.wbs_node_id
       AND NEW.linked_baseline_id IS NOT DISTINCT FROM OLD.linked_baseline_id THEN
        RETURN NULL;
    END IF;
    DELETE FROM public.procurement_package_wbs_nodes
     WHERE package_id = NEW.id AND position = 1 AND wbs_node_id <> NEW.wbs_node_id;
    UPDATE public.procurement_package_wbs_nodes
       SET linked_baseline_id = NEW.linked_baseline_id
     WHERE package_id = NEW.id;
    INSERT INTO public.procurement_package_wbs_nodes
        (tenant_id, project_id, package_id, wbs_node_id, linked_baseline_id, position)
    VALUES (NEW.tenant_id, NEW.project_id, NEW.id, NEW.wbs_node_id, NEW.linked_baseline_id, 1)
    ON CONFLICT (package_id, wbs_node_id) DO UPDATE
        SET position = 1, linked_baseline_id = EXCLUDED.linked_baseline_id;
    RETURN NULL;
END
$fn$
""",
    """
CREATE FUNCTION public.procurement_baseline_require_extra_wbs_links() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id) THEN
        RETURN NULL;
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.procurement_package_wbs_nodes l
        WHERE l.tenant_id = NEW.tenant_id AND l.project_id = NEW.project_id
          AND l.position > 1
          AND NOT EXISTS (
              SELECT 1 FROM public.wbs_baseline_nodes n
              WHERE n.baseline_id = (
                SELECT b.id FROM public.wbs_baselines b
                WHERE b.tenant_id = NEW.tenant_id AND b.project_id = NEW.project_id
                ORDER BY b.baseline_no DESC LIMIT 1
              ) AND n.node_id = l.wbs_node_id AND n.tenant_id = l.tenant_id AND n.project_id = l.project_id
          )
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation',
            CONSTRAINT = 'trg_procurement_baseline_require_extra_links',
            MESSAGE = 'PROCUREMENT_WBS_REASSIGNMENT_REQUIRED';
    END IF;
    RETURN NULL;
END
$fn$
""",
    (
        "CREATE TRIGGER trg_procurement_package_wbs_nodes_validate BEFORE INSERT OR UPDATE "
        f"ON public.{_TABLE} FOR EACH ROW "
        "EXECUTE FUNCTION public.procurement_package_wbs_node_validate()"
    ),
    (
        "CREATE TRIGGER trg_procurement_packages_sync_primary_node "
        "AFTER INSERT OR UPDATE OF wbs_node_id ON public.procurement_packages FOR EACH ROW "
        "EXECUTE FUNCTION public.procurement_package_sync_primary_wbs_node()"
    ),
    (
        "CREATE CONSTRAINT TRIGGER trg_procurement_baseline_require_extra_links "
        "AFTER INSERT ON public.wbs_baselines DEFERRABLE INITIALLY DEFERRED FOR EACH ROW "
        "EXECUTE FUNCTION public.procurement_baseline_require_extra_wbs_links()"
    ),
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261230_0001_procurement_package_wbs_nodes.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (
            SELECT 1 FROM public.procurement_package_wbs_nodes l
            WHERE NOT EXISTS (
                SELECT 1 FROM public.procurement_packages p
                WHERE p.id = l.package_id AND p.wbs_node_id = l.wbs_node_id
            )
        ) THEN
            RAISE EXCEPTION 'Cannot downgrade while a package links more than one WBS node';
        END IF;
    END $do$""")
    op.execute("DROP TRIGGER trg_procurement_baseline_require_extra_links ON public.wbs_baselines")
    op.execute("DROP TRIGGER trg_procurement_packages_sync_primary_node ON public.procurement_packages")
    op.execute(f"DROP TABLE public.{_TABLE}")
    op.execute("DROP FUNCTION public.procurement_baseline_require_extra_wbs_links()")
    op.execute("DROP FUNCTION public.procurement_package_sync_primary_wbs_node()")
    op.execute("DROP FUNCTION public.procurement_package_wbs_node_validate()")

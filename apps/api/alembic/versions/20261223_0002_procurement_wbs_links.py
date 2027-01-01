"""Operational purchase packages must belong to the approved WBS (ADR-037 D2)."""

from alembic import op

revision = "20261223_0002"
down_revision = "20261223_0001"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261223000200_procurement_wbs_links.sql"
_TABLES = ("procurement_packages", "procurement_package_wbs_history")
_TENANT = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"

UPGRADE_STATEMENTS = (
    """
CREATE TABLE public.procurement_packages (
    id uuid PRIMARY KEY,
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    reference text NOT NULL CHECK (reference = btrim(reference) AND length(reference) BETWEEN 1 AND 80),
    name text NOT NULL CHECK (name = btrim(name) AND length(name) BETWEEN 1 AND 255),
    wbs_node_id uuid NOT NULL,
    linked_baseline_id uuid NOT NULL,
    link_revision integer NOT NULL CHECK (link_revision > 0),
    UNIQUE (tenant_id, project_id, id),
    UNIQUE (tenant_id, project_id, reference),
    FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects (tenant_id, id) ON DELETE CASCADE,
    CONSTRAINT fk_procurement_package_current_wbs FOREIGN KEY (tenant_id, project_id, wbs_node_id)
        REFERENCES public.wbs_nodes (tenant_id, project_id, id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (tenant_id, project_id, linked_baseline_id)
        REFERENCES public.wbs_baselines (tenant_id, project_id, id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (linked_baseline_id, wbs_node_id)
        REFERENCES public.wbs_baseline_nodes (baseline_id, node_id) DEFERRABLE INITIALLY DEFERRED
)
""",
    """
CREATE TABLE public.procurement_package_wbs_history (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    package_id uuid NOT NULL,
    link_revision integer NOT NULL CHECK (link_revision > 0),
    baseline_id uuid NOT NULL,
    wbs_node_id uuid NOT NULL,
    linked_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (package_id, link_revision),
    FOREIGN KEY (tenant_id, project_id, package_id)
        REFERENCES public.procurement_packages (tenant_id, project_id, id) ON DELETE CASCADE,
    FOREIGN KEY (tenant_id, project_id, baseline_id)
        REFERENCES public.wbs_baselines (tenant_id, project_id, id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (baseline_id, wbs_node_id)
        REFERENCES public.wbs_baseline_nodes (baseline_id, node_id) DEFERRABLE INITIALLY DEFERRED
)
""",
    "CREATE INDEX ix_procurement_packages_node ON public.procurement_packages (tenant_id, project_id, wbs_node_id)",
    *(
        statement
        for table in _TABLES
        for statement in (
            f"REVOKE ALL ON public.{table} FROM PUBLIC",
            f"""DO $$ BEGIN
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                    REVOKE ALL ON public.{table} FROM anon;
                END IF;
                IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                    REVOKE ALL ON public.{table} FROM authenticated;
                END IF;
            END $$""",
            f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
            f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
            f"CREATE POLICY {table}_tenant_isolation ON public.{table} "
            f"USING ({_TENANT}) WITH CHECK ({_TENANT})",
        )
    ),
    """
CREATE FUNCTION public.procurement_package_validate_wbs_link() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
DECLARE active_baseline uuid;
BEGIN
    IF TG_OP = 'UPDATE' AND (NEW.tenant_id, NEW.project_id, NEW.id)
        IS DISTINCT FROM (OLD.tenant_id, OLD.project_id, OLD.id) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PACKAGE_SCOPE_IMMUTABLE';
    END IF;
    -- Same project lock as governed WBS apply. Read authority after obtaining it.
    PERFORM 1 FROM public.projects WHERE tenant_id = NEW.tenant_id AND id = NEW.project_id FOR KEY SHARE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PROJECT_REQUIRED';
    END IF;
    SELECT b.id INTO active_baseline FROM public.wbs_baselines b
      JOIN public.wbs_change_sets cs ON cs.id = b.source_change_set_id
       AND cs.tenant_id = b.tenant_id AND cs.project_id = b.project_id AND cs.status = 'APPLIED'
      WHERE b.tenant_id = NEW.tenant_id AND b.project_id = NEW.project_id
      ORDER BY b.baseline_no DESC LIMIT 1;
    IF active_baseline IS NULL OR NOT EXISTS (
        SELECT 1 FROM public.wbs_baseline_nodes n
         WHERE n.baseline_id = active_baseline AND n.node_id = NEW.wbs_node_id
           AND n.tenant_id = NEW.tenant_id AND n.project_id = NEW.project_id
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_APPROVED_WBS_NODE_REQUIRED';
    END IF;
    IF TG_OP = 'INSERT' THEN
        NEW.linked_baseline_id := active_baseline;
        NEW.link_revision := 1;
    ELSIF NEW.wbs_node_id IS DISTINCT FROM OLD.wbs_node_id THEN
        NEW.linked_baseline_id := active_baseline;
        NEW.link_revision := OLD.link_revision + 1;
    ELSE
        NEW.linked_baseline_id := OLD.linked_baseline_id;
        NEW.link_revision := OLD.link_revision;
    END IF;
    RETURN NEW;
END
$fn$
""",
    """
CREATE FUNCTION public.procurement_package_record_wbs_link() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF TG_OP = 'INSERT' OR NEW.link_revision <> OLD.link_revision THEN
        INSERT INTO public.procurement_package_wbs_history
            (tenant_id, project_id, package_id, link_revision, baseline_id, wbs_node_id)
        VALUES (NEW.tenant_id, NEW.project_id, NEW.id, NEW.link_revision, NEW.linked_baseline_id, NEW.wbs_node_id);
    END IF;
    RETURN NULL;
END
$fn$
""",
    """
CREATE FUNCTION public.procurement_baseline_require_current_wbs_links() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.projects p WHERE p.tenant_id = NEW.tenant_id AND p.id = NEW.project_id) THEN
        RETURN NULL;
    END IF;
    IF EXISTS (
        SELECT 1 FROM public.procurement_packages p
        WHERE p.tenant_id = NEW.tenant_id AND p.project_id = NEW.project_id
          AND NOT EXISTS (
              SELECT 1 FROM public.wbs_baseline_nodes n
              WHERE n.baseline_id = (
                SELECT b.id FROM public.wbs_baselines b
                WHERE b.tenant_id = NEW.tenant_id AND b.project_id = NEW.project_id
                ORDER BY b.baseline_no DESC LIMIT 1
              ) AND n.node_id = p.wbs_node_id AND n.tenant_id = p.tenant_id AND n.project_id = p.project_id
          )
    ) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation',
            CONSTRAINT = 'trg_procurement_baseline_require_links', MESSAGE = 'PROCUREMENT_WBS_REASSIGNMENT_REQUIRED';
    END IF;
    RETURN NULL;
END
$fn$
""",
    """
CREATE FUNCTION public.procurement_baseline_lock_project() RETURNS trigger
LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
BEGIN
    PERFORM 1 FROM public.projects WHERE tenant_id = NEW.tenant_id AND id = NEW.project_id FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'PROCUREMENT_PROJECT_REQUIRED';
    END IF;
    RETURN NEW;
END
$fn$
""",
    "CREATE TRIGGER trg_procurement_baseline_lock_project BEFORE INSERT ON public.wbs_baselines "
    "FOR EACH ROW EXECUTE FUNCTION public.procurement_baseline_lock_project()",
    "CREATE TRIGGER trg_procurement_packages_validate_link BEFORE INSERT OR UPDATE "
    "ON public.procurement_packages FOR EACH ROW EXECUTE FUNCTION public.procurement_package_validate_wbs_link()",
    "CREATE TRIGGER trg_procurement_packages_record_link AFTER INSERT OR UPDATE "
    "ON public.procurement_packages FOR EACH ROW EXECUTE FUNCTION public.procurement_package_record_wbs_link()",
    "CREATE CONSTRAINT TRIGGER trg_procurement_baseline_require_links AFTER INSERT ON public.wbs_baselines "
    "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.procurement_baseline_require_current_wbs_links()",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261223_0002_procurement_wbs_links.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute("""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.procurement_packages) THEN
            RAISE EXCEPTION 'Cannot downgrade with operational procurement packages';
        END IF;
    END $do$""")
    op.execute("DROP TRIGGER trg_procurement_baseline_require_links ON public.wbs_baselines")
    op.execute("DROP TRIGGER trg_procurement_baseline_lock_project ON public.wbs_baselines")
    for table in reversed(_TABLES):
        op.execute(f"DROP TABLE public.{table}")
    op.execute("DROP FUNCTION public.procurement_baseline_require_current_wbs_links()")
    op.execute("DROP FUNCTION public.procurement_baseline_lock_project()")
    op.execute("DROP FUNCTION public.procurement_package_record_wbs_link()")
    op.execute("DROP FUNCTION public.procurement_package_validate_wbs_link()")

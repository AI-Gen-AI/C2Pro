"""Store Phase 2 role proposals separately from an explicit human admission."""

from alembic import op

revision = "20261223_0005"
down_revision = "20261223_0004"
branch_labels = None
depends_on = None

SUPABASE_MIRROR = "20261223000500_role_proposal_review.sql"
_SCOPE = "tenant_id = NULLIF(current_setting('app.current_tenant', true), '')::uuid"
_PROPOSALS = "project_role_proposals"
_ADMISSIONS = "project_role_proposal_admissions"
_CODES = "'quality', 'site_safety', 'release_governance', 'operations_handover'"


def _rls(table: str) -> tuple[str, ...]:
    return (
        f"REVOKE ALL ON public.{table} FROM PUBLIC",
        f"""DO $do$ BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE ALL ON public.{table} FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE ALL ON public.{table} FROM authenticated;
            END IF;
        END $do$""",
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY",
        f"CREATE POLICY {table}_read ON public.{table} FOR SELECT USING ({_SCOPE})",
        f"CREATE POLICY {table}_insert ON public.{table} FOR INSERT WITH CHECK ({_SCOPE})",
    )


UPGRADE_STATEMENTS = (
    f"""
CREATE TABLE public.{_PROPOSALS} (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    id uuid NOT NULL,
    role_code text NOT NULL CHECK (role_code IN ({_CODES})),
    document_id uuid NOT NULL,
    revision_id uuid NOT NULL,
    clause_id uuid NOT NULL,
    reviewed_revisions uuid[] NOT NULL CHECK (
        cardinality(reviewed_revisions) BETWEEN 1 AND 120
        AND array_ndims(reviewed_revisions) = 1
        AND array_position(reviewed_revisions, NULL) IS NULL
        AND revision_id = ANY(reviewed_revisions)
    ),
    proposed_by uuid NOT NULL,
    proposed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, project_id, id),
    UNIQUE (tenant_id, project_id, id, role_code),
    FOREIGN KEY (tenant_id, project_id) REFERENCES public.projects (tenant_id, id) ON DELETE CASCADE
)
""",
    f"""
CREATE TABLE public.{_ADMISSIONS} (
    tenant_id uuid NOT NULL,
    project_id uuid NOT NULL,
    proposal_id uuid NOT NULL,
    role_id uuid NOT NULL,
    role_code text NOT NULL,
    origin text GENERATED ALWAYS AS ('propuesto por C2Pro'::text) STORED,
    accepted_by uuid NOT NULL,
    accepted_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (tenant_id, project_id, proposal_id),
    UNIQUE (tenant_id, project_id, role_id),
    UNIQUE (tenant_id, project_id, role_code),
    FOREIGN KEY (tenant_id, project_id, proposal_id, role_code)
        REFERENCES public.{_PROPOSALS} (tenant_id, project_id, id, role_code) ON DELETE CASCADE
)
""",
    *_rls(_PROPOSALS),
    *_rls(_ADMISSIONS),
    f"""
CREATE FUNCTION public.project_role_review_guard()
RETURNS trigger LANGUAGE plpgsql SECURITY INVOKER SET search_path = public, pg_temp AS $fn$
DECLARE
    candidate public.{_PROPOSALS}%ROWTYPE;
    actor uuid;
    approved uuid[];
    ambiguous boolean;
BEGIN
    IF TG_TABLE_NAME = '{_PROPOSALS}' THEN
        candidate := NEW;
        actor := NEW.proposed_by;
        NEW.proposed_at := clock_timestamp();
    ELSE
        SELECT p.* INTO candidate FROM public.{_PROPOSALS} p
        WHERE (p.tenant_id, p.project_id, p.id, p.role_code)
              = (NEW.tenant_id, NEW.project_id, NEW.proposal_id, NEW.role_code);
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'foreign_key_violation', MESSAGE = 'Role proposal unavailable';
        END IF;
        actor := NEW.accepted_by;
        NEW.accepted_at := clock_timestamp();
    END IF;

    IF NOT EXISTS (SELECT 1 FROM public.users u WHERE u.id = actor
        AND u.tenant_id = candidate.tenant_id AND u.is_active AND u.role::text IN ('admin', 'user')) THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'An active project editor is required';
    END IF;

    -- The D5 approval rule requires explicit active trusted lineage. Pending revisions do not
    -- move it, and competing active trusted revisions of one contract make the set unusable.
    SELECT array_agg(x.version_id), COALESCE(bool_or(x.version_count <> 1 OR NOT x.valid_lineage), false)
        INTO approved, ambiguous
    FROM (
        SELECT (array_agg(DISTINCT a.document_revision_id))[1] AS version_id,
            count(DISTINCT a.document_revision_id) AS version_count,
            bool_and(v.revision_id IS NOT NULL) AS valid_lineage
        FROM public.documents d
        JOIN public.document_artifacts a ON (a.document_id, a.tenant_id, a.project_id) = (d.id, d.tenant_id, d.project_id)
        LEFT JOIN public.document_revisions v ON (v.revision_id, v.document_id, v.tenant_id, v.project_id)
            = (a.document_revision_id, d.id, d.tenant_id, d.project_id)
        WHERE (d.tenant_id, d.project_id) = (candidate.tenant_id, candidate.project_id)
            AND d.document_type::text = 'contract' AND a.trust_state = 'trusted'
            AND a.lifecycle_status = 'active' AND a.document_revision_id IS NOT NULL
        GROUP BY d.id
    ) x;
    IF ambiguous OR approved IS NULL OR cardinality(approved) <> cardinality(candidate.reviewed_revisions)
        OR NOT (approved @> candidate.reviewed_revisions AND approved <@ candidate.reviewed_revisions)
        OR NOT EXISTS (
            SELECT 1 FROM public.clauses c
            JOIN public.document_revisions v ON (v.revision_id, v.document_id, v.tenant_id, v.project_id)
                = (c.revision_id, c.document_id, c.tenant_id, c.project_id)
            WHERE (c.id, c.revision_id, c.document_id, c.tenant_id, c.project_id) =
                (candidate.clause_id, candidate.revision_id, candidate.document_id, candidate.tenant_id, candidate.project_id)
            AND EXISTS (
                SELECT 1 FROM public.documents d WHERE (d.id, d.tenant_id, d.project_id) = (c.document_id, c.tenant_id, c.project_id)
                    AND d.document_type::text = 'contract'
            )
            AND NULLIF(BTRIM(c.full_text), '') IS NOT NULL
        ) THEN
        RAISE EXCEPTION USING ERRCODE = 'check_violation', MESSAGE = 'Approved role proposal evidence has changed';
    END IF;
    RETURN NEW;
END
$fn$
""",
    f"""CREATE TRIGGER trg_role_proposal_review_guard BEFORE INSERT ON public.{_PROPOSALS}
    FOR EACH ROW EXECUTE FUNCTION public.project_role_review_guard()""",
    f"""CREATE TRIGGER trg_role_admission_review_guard BEFORE INSERT ON public.{_ADMISSIONS}
    FOR EACH ROW EXECUTE FUNCTION public.project_role_review_guard()""",
)


def supabase_sql() -> str:
    return (
        "-- Mirror of 20261223_0005_role_proposal_review.py\n"
        + "\n\n".join(statement.strip() + ";" for statement in UPGRADE_STATEMENTS)
        + "\n"
    )


def upgrade() -> None:
    for statement in UPGRADE_STATEMENTS:
        op.execute(statement)


def downgrade() -> None:
    op.execute(f"""DO $do$ BEGIN
        PERFORM set_config('row_security', 'off', true);
        IF EXISTS (SELECT 1 FROM public.{_ADMISSIONS}) OR EXISTS (SELECT 1 FROM public.{_PROPOSALS}) THEN
            RAISE EXCEPTION 'Cannot downgrade once role proposals or admissions have been recorded';
        END IF;
    END $do$""")
    op.execute(f"DROP TABLE public.{_ADMISSIONS}")
    op.execute(f"DROP TABLE public.{_PROPOSALS}")
    op.execute("DROP FUNCTION public.project_role_review_guard()")

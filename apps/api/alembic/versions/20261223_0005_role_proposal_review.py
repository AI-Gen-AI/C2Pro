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
    contract_docs uuid[];
    current_contract_docs uuid[];
    cutoff timestamp;
    approved uuid[];
    ambiguous boolean;
BEGIN
    IF TG_TABLE_NAME = '{_PROPOSALS}' THEN
        candidate := NEW;
        actor := NEW.proposed_by;
    ELSE
        SELECT p.* INTO candidate FROM public.{_PROPOSALS} p
        WHERE (p.tenant_id, p.project_id, p.id, p.role_code)
              = (NEW.tenant_id, NEW.project_id, NEW.proposal_id, NEW.role_code);
        IF NOT FOUND THEN
            RAISE EXCEPTION USING ERRCODE = 'foreign_key_violation', MESSAGE = 'Role proposal unavailable';
        END IF;
        actor := NEW.accepted_by;
    END IF;

    IF candidate.tenant_id IS DISTINCT FROM NULLIF(current_setting('app.current_tenant', true), '')::uuid THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'Role review tenant scope required';
    END IF;
    -- The validation after waiting must see committed replacements. Taking these locks in an
    -- older snapshot cannot refresh the contract set, so do not operate in that isolation mode.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION USING ERRCODE = 'serialization_failure', MESSAGE = 'Role review requires READ COMMITTED';
    END IF;

    -- Same order as HITL finalization/materialization: document(s), then project, then evidence.
    -- Canonical contract approvals/replacements hold the document before changing its review or artifact.
    SELECT array_agg(locked.id ORDER BY locked.id) INTO contract_docs FROM (
        SELECT d.id FROM public.documents d
        WHERE (d.tenant_id, d.project_id) = (candidate.tenant_id, candidate.project_id)
            AND d.document_type::text = 'contract'
        ORDER BY d.id FOR SHARE OF d
    ) locked;
    PERFORM p.id FROM public.projects p
        WHERE (p.tenant_id, p.id) = (candidate.tenant_id, candidate.project_id) FOR UPDATE OF p;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'Role review project unavailable';
    END IF;
    SELECT array_agg(d.id ORDER BY d.id) INTO current_contract_docs FROM public.documents d
        WHERE (d.tenant_id, d.project_id) = (candidate.tenant_id, candidate.project_id)
            AND d.document_type::text = 'contract';
    IF current_contract_docs IS DISTINCT FROM contract_docs THEN
        RAISE EXCEPTION USING ERRCODE = 'serialization_failure', MESSAGE = 'Role review contract scope changed';
    END IF;

    -- Keep authority rows stable through the caller's commit. Include pending review and artifact rows,
    -- not just the rows that happen to be approved before we acquire the locks.
    PERFORM r.id FROM public.review_items r
        WHERE (r.tenant_id, r.project_id) = (candidate.tenant_id, candidate.project_id)
            AND r.document_id = ANY(contract_docs) ORDER BY r.id FOR SHARE OF r;
    PERFORM a.artifact_id FROM public.document_artifacts a
        WHERE (a.tenant_id, a.project_id) = (candidate.tenant_id, candidate.project_id)
            AND a.document_id = ANY(contract_docs) ORDER BY a.artifact_id FOR SHARE OF a;
    PERFORM u.id FROM public.users u WHERE u.id = actor
        AND u.tenant_id = candidate.tenant_id AND u.is_active AND u.role::text IN ('admin', 'user') FOR SHARE OF u;
    IF NOT FOUND THEN
        RAISE EXCEPTION USING ERRCODE = 'insufficient_privilege', MESSAGE = 'An active project editor is required';
    END IF;
    PERFORM c.id FROM public.clauses c
        WHERE (c.id, c.revision_id, c.document_id, c.tenant_id, c.project_id) =
            (candidate.clause_id, candidate.revision_id, candidate.document_id, candidate.tenant_id, candidate.project_id)
        FOR SHARE OF c;
    cutoff := clock_timestamp() AT TIME ZONE 'UTC';
    IF TG_TABLE_NAME = '{_PROPOSALS}' THEN
        NEW.proposed_at := cutoff AT TIME ZONE 'UTC';
    ELSE
        NEW.accepted_at := cutoff AT TIME ZONE 'UTC';
    END IF;

    -- Frozen SQL equivalent of Health contract_receipt: exact reviewed revision, unique human
    -- APPROVED/CLOSED record pinning id/version/hash, active trusted non-structured artifact, cutoff.
    -- The approved_by record comes from the authorized HITL path; current grants are not retroactive.
    SELECT array_agg(x.version_id), COALESCE(bool_or(x.receipt_count <> 1), false)
        INTO approved, ambiguous
    FROM (
        SELECT (array_agg(v.revision_id))[1] AS version_id, count(*) AS receipt_count
        FROM public.documents d
        JOIN public.document_artifacts a ON (a.document_id, a.tenant_id, a.project_id) = (d.id, d.tenant_id, d.project_id)
        JOIN public.document_revisions v ON (v.revision_id, v.document_id, v.tenant_id, v.project_id)
            = (a.document_revision_id, d.id, d.tenant_id, d.project_id)
        JOIN public.review_items r ON (r.tenant_id, r.project_id, r.document_id) = (d.tenant_id, d.project_id, d.id)
            AND r.approved_by IS NOT NULL AND r.current_status::text IN ('APPROVED', 'CLOSED')
            AND r.review_metadata->'candidate_binding'->>'artifact_id' = a.artifact_id::text
            AND r.review_metadata->'candidate_binding'->>'artifact_version' = a.artifact_version::text
            AND r.review_metadata->'candidate_binding'->>'artifact_hash' = a.artifact_hash
        WHERE (d.tenant_id, d.project_id) = (candidate.tenant_id, candidate.project_id)
            AND d.document_type::text = 'contract' AND a.trust_state = 'trusted' AND a.lifecycle_status = 'active'
            AND NOT (a.payload ? 'structured_source') AND r.approved_at <= cutoff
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

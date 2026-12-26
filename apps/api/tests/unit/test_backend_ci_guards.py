"""TS-CI-BACKEND-GUARDS-001

Regression checks for backend CI workflow prerequisites.
"""

from __future__ import annotations

import json
import tomllib
from pathlib import Path


def test_unit_workflow_excludes_integration_marked_tests() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "ci.yml"
    contents = workflow.read_text(encoding="utf-8")

    assert '-m "not integration"' in contents
    assert "--cov-report=xml:coverage.xml" in contents
    assert "backend-coverage:" in contents
    assert "cp coverage-data/c25-c26-security/.coverage.c25_c26* ." in contents
    assert "coverage combine" in contents
    assert "--fail-under=70" in contents
    assert "backend-coverage:$RESULT_BACKEND_COVERAGE" in contents


def test_coverage_policy_uses_current_baselines_and_high_patch_target() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    codecov_config = (repo_root / "codecov.yml").read_text(encoding="utf-8")
    frontend_config = (repo_root / "apps" / "web" / "vitest.config.mts").read_text(encoding="utf-8")
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    assert "target: 70%" in codecov_config
    assert "threshold: 0.5%" in codecov_config
    assert "target: 80%" in codecov_config
    assert "threshold: 0%" in codecov_config
    assert "statements: 79" in frontend_config
    assert "branches: 65" in frontend_config
    assert "functions: 78" in frontend_config
    assert "lines: 80" in frontend_config
    assert "pnpm test:coverage" in workflow
    assert "flags: frontend" in workflow


def test_database_backed_ci_workflows_export_test_database_url() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    workflow_paths = [
        repo_root / ".github" / "workflows" / "ci.yml",
        repo_root / ".github" / "workflows" / "real-document-operability.yml",
        repo_root / ".github" / "workflows" / "i13-real-e2e-scheduled.yml",
    ]

    for workflow in workflow_paths:
        contents = workflow.read_text(encoding="utf-8")
        assert "DATABASE_URL: postgresql://postgres:postgres@localhost:5433/c2pro_test" in contents
        assert (
            "TEST_DATABASE_URL: postgresql://postgres:postgres@localhost:5433/c2pro_test"
            in contents
        )


def test_test_compose_uses_pgvector_image() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    compose_file = repo_root / "docker-compose.test.yml"
    contents = compose_file.read_text(encoding="utf-8")

    assert "pgvector/pgvector:pg15" in contents


def test_hitl_auth_script_does_not_embed_real_jwt() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    script = repo_root / "scripts" / "test_hitl_auth.py"
    contents = script.read_text(encoding="utf-8")

    assert "eyJhbGciOiJIUzI1Ni" not in contents


def test_openapi_schema_examples_do_not_use_jwt_like_placeholders() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    schema_paths = [
        repo_root / "apps" / "web" / "schema" / "api.json",
        repo_root / "docs" / "api" / "openapi.yaml",
    ]

    for schema in schema_paths:
        contents = schema.read_text(encoding="utf-8")
        assert '"access_token": "eyJ' not in contents
        assert '"refresh_token": "eyJ' not in contents
        assert "access_token: eyJ" not in contents
        assert "refresh_token: eyJ" not in contents


def test_qa_swarm_context_analyzer_uses_ast_parent_map() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    analyzer = repo_root / "scripts" / "agents" / "qa_swarm" / "context_analyzer_agent.py"
    contents = analyzer.read_text(encoding="utf-8")

    assert "ast.iter_child_nodes(parent)" in contents
    assert 'node in getattr(parent, "body", [])' not in contents


def test_frontend_e2e_workflows_export_clerk_test_keys() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    workflows = [
        repo_root / ".github" / "workflows" / "ci.yml",
    ]

    for workflow in workflows:
        contents = workflow.read_text(encoding="utf-8")
        assert "NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY:" in contents
        assert "CLERK_PUBLISHABLE_KEY:" in contents
        assert "CLERK_SECRET_KEY: ${{ secrets.CLERK_SECRET_KEY }}" in contents
        assert "CLERK_TESTING_TOKEN: ${{ secrets.CLERK_TESTING_TOKEN }}" in contents
        # QA-338: the E2E smoke is gated behind RUN_FULL_E2E until a backend+seed
        # harness exists; verify both the gate flag and the skip-notice path remain.
        assert "RUN_FULL_E2E" in contents
        assert "E2E smoke skipped" in contents


def test_frontend_api_generation_check_formats_orval_output_before_diff() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    package_json = repo_root / "apps" / "web" / "package.json"
    contents = package_json.read_text(encoding="utf-8")

    assert '"generate:api:check"' in contents
    assert "pnpm exec prettier --write lib/api/generated schema/api.json" in contents
    assert "git diff --exit-code -- lib/api/generated schema/api.json" in contents


def test_real_document_operability_workflow_runs_required_quality_gates() -> None:
    """Test Suite ID: TASK-OPS-DOCFLOW-012, TASK-OPS-DOCFLOW-013, TASK-OPS-DOCFLOW-014, TASK-OPS-DOCFLOW-015, TASK-OPS-DOCFLOW-016."""

    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "real-document-operability.yml"

    assert workflow.exists()
    contents = workflow.read_text(encoding="utf-8")

    assert "TASK-OPS-DOCFLOW-012" in contents
    assert 'C2PRO_AI_MOCK: "1"' in contents
    assert "python -m pytest tests/integration/document_flow/ -q" in contents
    assert (
        "python -m pytest tests/unit/core/ai/ "
        "--cov=src/core/ai --cov-report=term-missing --cov-fail-under=70 -q"
    ) in contents
    assert (
        "tests/unit/core/observability tests/unit/core/resilience tests/unit/core/security"
        in contents
    )
    assert (
        "--cov=src/core/observability --cov=src/core/resilience --cov=src/core/security" in contents
    )
    assert "python -m pytest tests/ -x -q" in contents
    assert "python -m evals.run_evals" in contents
    assert "python -m pytest tests/evals/test_golden_corpus.py -q" in contents
    assert "pnpm lint" in contents
    assert "real-document-operability-blockers.md" in contents
    assert "TASK-COH-V2-VERSIONING-006" in contents
    assert "TASK-OPS-DOCFLOW-016" not in contents
    assert "src.alerts.router" not in contents
    assert "get_bom_repository" not in contents
    assert "TASK-OPS-DOCFLOW-015" not in contents
    assert "No module named 'schemathesis'" not in contents
    assert "Upload blocker tracking" in contents
    assert "TASK-OPS-DOCFLOW-014" not in contents
    assert "golden.evaluators" not in contents
    assert "TASK-OPS-DOCFLOW-013" not in contents
    assert "test_hitl_resume_metrics.py::test_checkpoint_load_errors_are_recorded" not in contents


def test_backend_requirements_include_schemathesis_contract_dependency() -> None:
    """Test Suite ID: TASK-OPS-DOCFLOW-015."""

    repo_root = Path(__file__).resolve().parents[4]
    requirements = repo_root / "apps" / "api" / "requirements.txt"
    contents = requirements.read_text(encoding="utf-8")

    assert "schemathesis>=4.24.3" in contents


def test_backend_requirements_keep_tenacity_in_schemathesis_compatible_range() -> None:
    """Test Suite ID: TASK-OPS-DOCFLOW-015."""

    repo_root = Path(__file__).resolve().parents[4]
    requirements = repo_root / "apps" / "api" / "requirements.txt"
    requirement_lines = requirements.read_text(encoding="utf-8").splitlines()
    tenacity_requirement = next(
        line.split("#", maxsplit=1)[0].strip()
        for line in requirement_lines
        if line.startswith("tenacity")
    )

    package_name, version_range = tenacity_requirement.split(">=", maxsplit=1)
    lower_bound, upper_bound = version_range.split(",", maxsplit=1)

    assert package_name == "tenacity"
    assert tuple(int(part) for part in lower_bound.split(".")) >= (9, 1, 2)
    assert upper_bound == "<10.0"


def test_dependency_audit_resolves_backend_transitive_dependencies() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001, TASK-DEV-013."""

    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "dependency-audit.yml"
    contents = workflow.read_text(encoding="utf-8")

    assert "pip-audit -r apps/api/requirements.txt" in contents
    assert "--disable-pip" not in contents
    assert "--no-deps" not in contents


def test_backend_requirements_include_langchain_anthropic_compatible_sdk() -> None:
    """Test Suite ID: TASK-BCK-078."""

    repo_root = Path(__file__).resolve().parents[4]
    requirements = repo_root / "apps" / "api" / "requirements.txt"
    sprint_requirements = repo_root / "apps" / "api" / "requirements-sprint1.txt"
    contents = requirements.read_text(encoding="utf-8")
    sprint_contents = sprint_requirements.read_text(encoding="utf-8")

    assert "langchain-anthropic==1.4.8" in contents
    assert "anthropic>=0.120.0,<1.0.0" in contents
    assert "pydantic-settings>=2.15.0,<3.0.0" in contents
    assert "pydantic-settings>=2.15.0,<3.0.0" in sprint_contents
    assert "supabase==2.31.0" in contents
    assert "httpx>=0.28.1,<1.0.0" in contents
    assert "uvicorn[standard]>=0.52.1,<1.0.0" in contents
    assert "uvicorn[standard]>=0.52.1,<1.0.0" in sprint_contents
    assert "websockets>=13.0.0,<17.0" in contents
    assert "anthropic==0.18.1" not in contents
    assert "pydantic-settings==2.1.0" not in contents
    assert "supabase==2.5.0" not in contents
    assert "httpx==0.27.0" not in contents
    assert "httpx>=0.27.1,<1.0.0" not in contents
    assert "uvicorn[standard]==0.27.1" not in contents
    assert "websockets==12.0" not in contents


def test_backend_requirements_has_single_psycopg_constraint() -> None:
    """TASK-DEV-028: Ensure apps/api/requirements.txt contains exactly one psycopg[binary] line."""
    repo_root = Path(__file__).resolve().parents[4]
    requirements = repo_root / "apps" / "api" / "requirements.txt"
    assert requirements.exists()
    lines = requirements.read_text(encoding="utf-8").splitlines()
    psycopg_lines = [ln for ln in lines if "psycopg[binary]" in ln]
    assert len(psycopg_lines) == 1, (
        f"Found multiple/zero psycopg[binary] constraints: {psycopg_lines}"
    )


def test_production_contract_drift_repair_migration_restores_alerts_and_stakeholders_columns() -> (
    None
):
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001, TASK-BCK-051."""

    repo_root = Path(__file__).resolve().parents[4]
    migration = (
        repo_root
        / "apps"
        / "api"
        / "alembic"
        / "versions"
        / "20260516_0001_repair_alerts_stakeholders_contract_drift.py"
    )
    contents = migration.read_text(encoding="utf-8")

    assert "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS category" in contents
    assert "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS description" in contents
    assert "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS affected_entities" in contents
    assert "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS alert_metadata" in contents
    assert "ALTER TABLE stakeholders ADD COLUMN IF NOT EXISTS approval_status" in contents
    assert "ALTER TABLE stakeholders ADD COLUMN IF NOT EXISTS stakeholder_metadata" in contents
    assert "column_name = 'message'" in contents
    assert "UPDATE alerts SET description = COALESCE(description, message, '')" in contents
    assert (
        "ELSE\n                UPDATE alerts SET description = COALESCE(description, '')"
        in contents
    )
    assert "column_name = 'metadata'" in contents
    assert (
        "SET stakeholder_metadata = COALESCE(stakeholder_metadata, metadata, '{}'::jsonb)"
        in contents
    )
    assert "SET stakeholder_metadata = COALESCE(stakeholder_metadata, '{}'::jsonb)" in contents


def test_followup_alerts_drift_repair_adds_related_clause_ids_in_new_revision() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001, TASK-BCK-054."""

    repo_root = Path(__file__).resolve().parents[4]
    migration = (
        repo_root
        / "apps"
        / "api"
        / "alembic"
        / "versions"
        / "20260516_0002_add_alerts_related_clause_ids.py"
    )
    contents = migration.read_text(encoding="utf-8")

    assert 'revision: str = "20260516_0002"' in contents
    assert 'down_revision: str | None = "20260516_0001"' in contents
    assert "ALTER TABLE alerts" in contents
    assert "ADD COLUMN IF NOT EXISTS related_clause_ids UUID[]" in contents


def test_hotfix_migration_chain_has_no_duplicate_revisions() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001, TASK-BCK-056."""

    repo_root = Path(__file__).resolve().parents[4]
    versions_dir = repo_root / "apps" / "api" / "alembic" / "versions"
    revision_markers = [
        path.read_text(encoding="utf-8") for path in versions_dir.glob("20260516_000*.py")
    ]

    assert sum('revision: str = "20260516_0002"' in contents for contents in revision_markers) == 1
    assert sum('revision: str = "20260516_0003"' in contents for contents in revision_markers) == 1
    assert sum('revision: str = "20260516_0004"' in contents for contents in revision_markers) == 1


def test_document_type_drift_repair_normalizes_legacy_enum_name() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001, TASK-BCK-055."""

    repo_root = Path(__file__).resolve().parents[4]
    migration = (
        repo_root
        / "apps"
        / "api"
        / "alembic"
        / "versions"
        / "20260516_0004_repair_document_type_enum_drift.py"
    )
    contents = migration.read_text(encoding="utf-8")

    assert 'revision: str = "20260516_0004"' in contents
    assert 'down_revision: str | None = "20260516_0003"' in contents
    assert "typname = 'documenttype'" in contents
    assert "typname = 'document_type'" in contents
    assert "ALTER TABLE documents" in contents
    assert "ALTER COLUMN document_type TYPE document_type" in contents


def test_pnpm_action_setup_uses_package_manager_version() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    workflows = sorted((repo_root / ".github" / "workflows").glob("*.yml"))

    offenders = [
        workflow.relative_to(repo_root).as_posix()
        for workflow in workflows
        if _uses_explicit_pnpm_version(workflow.read_text(encoding="utf-8"))
    ]

    assert offenders == []


def _uses_explicit_pnpm_version(contents: str) -> bool:
    """Detect forbidden pnpm version blocks without regex backtracking."""

    lines = [line.strip() for line in contents.splitlines()]
    for index in range(len(lines) - 2):
        if (
            lines[index].startswith("uses: pnpm/action-setup@")
            and lines[index + 1] == "with:"
            and lines[index + 2].startswith("version:")
        ):
            return True
    return False


def test_wireframe_coverage_installs_pnpm_before_node_cache_setup() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "wireframe-coverage.yml"
    contents = workflow.read_text(encoding="utf-8")

    assert contents.index("uses: pnpm/action-setup@") < contents.index("uses: actions/setup-node@")
    assert "run: pnpm dlx tsx apps/web/scripts/wireframe_coverage.ts --ci" in contents


def test_gitleaks_config_is_valid_toml() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    config = repo_root / ".gitleaks.toml"

    parsed = tomllib.loads(config.read_text(encoding="utf-8"))

    assert "allowlist" in parsed


def test_agent_swarm_dependencies_pin_langgraph_stack() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    requirements = repo_root / "scripts" / "agents" / "requirements.txt"
    contents = requirements.read_text(encoding="utf-8")

    assert "langgraph==1.1.9" in contents
    assert "langchain>=0.2.0,<0.4.0" not in contents


def test_code_auditor_skips_when_anthropic_secret_is_missing() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    agent = repo_root / "scripts" / "agents" / "code_auditor_agent.py"
    contents = agent.read_text(encoding="utf-8")

    assert 'os.environ.get("ANTHROPIC_API_KEY", "").strip()' in contents
    assert "ANTHROPIC_API_KEY is not configured" in contents


def test_alerts_impact_level_contract_has_idempotent_repair_migration() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""

    repo_root = Path(__file__).resolve().parents[4]
    migration = (
        repo_root
        / "apps"
        / "api"
        / "alembic"
        / "versions"
        / "20260601_0001_repair_alerts_impact_level_drift.py"
    )

    contents = migration.read_text(encoding="utf-8")

    assert "ALTER TABLE alerts ADD COLUMN IF NOT EXISTS impact_level" in contents
    assert 'revision: str = "20260601_0001"' in contents
    assert 'down_revision: str | None = "20260530_0001"' in contents


def test_backend_pytest_uses_importlib_mode_for_golden_package_isolation() -> None:
    """Test Suite ID: TASK-OPS-DOCFLOW-014."""

    repo_root = Path(__file__).resolve().parents[4]
    pyproject = repo_root / "apps" / "api" / "pyproject.toml"
    contents = pyproject.read_text(encoding="utf-8")

    assert '"--import-mode=importlib"' in contents


def test_backend_integration_job_is_required_gate_in_ci_workflow() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001."""
    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "ci.yml"
    contents = workflow.read_text(encoding="utf-8")

    # Prove backend-integration is in REQUIRED_JOBS
    assert '"backend-integration:$RESULT_BACKEND_INTEGRATION"' in contents

    # Prove it is NOT in ADVISORY_JOBS
    advisory_block_started = False
    advisory_jobs = []
    for line in contents.splitlines():
        line_stripped = line.strip()
        if "ADVISORY_JOBS=(" in line_stripped:
            advisory_block_started = True
            continue
        if advisory_block_started:
            if ")" in line_stripped:
                advisory_block_started = False
                break
            advisory_jobs.append(line_stripped.strip('"'))

    assert "backend-integration" not in [job.split(":")[0] for job in advisory_jobs]
    # backend-typecheck (mypy ratchet) promoted to a required gate after EPIC-MYPY-STRICT.
    assert "backend-typecheck" not in [job.split(":")[0] for job in advisory_jobs]
    assert '"backend-typecheck:$RESULT_BACKEND_TYPECHECK"' in contents

    # Prove the job name and workflow comments no longer call it advisory
    assert "Backend Integration Tests (advisory)" not in contents
    assert "Advisory notice" not in contents


def test_frontend_build_job_present_and_required_in_ci_workflow() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001 (TASK-DEV-018)."""
    repo_root = Path(__file__).resolve().parents[4]
    workflow = repo_root / ".github" / "workflows" / "ci.yml"
    contents = workflow.read_text(encoding="utf-8")

    import yaml

    parsed = yaml.safe_load(contents)
    jobs = parsed["jobs"]

    # The job exists, runs a production build, and is gated on the same
    # frontend path filter as the other frontend-lane jobs.
    assert "frontend-build" in jobs
    frontend_build = jobs["frontend-build"]
    assert frontend_build["needs"] == "detect-changes"
    assert frontend_build["if"] == "needs.detect-changes.outputs.frontend == 'true'"
    step_commands = [step.get("run", "") for step in frontend_build["steps"]]
    assert any("pnpm build" in cmd for cmd in step_commands)

    # ci-status must wait on it so a build break is visible in the summary...
    assert "frontend-build" in jobs["ci-status"]["needs"]

    # ...and it is REQUIRED (TASK-DEV-032: promoted 2026-07-19 after a stable
    # green streak; skipped-by-path-filter still counts as pass in the join).
    assert '"frontend-build:$RESULT_FRONTEND_BUILD"' in contents

    advisory_block_started = False
    advisory_jobs: list[str] = []
    required_block_started = False
    required_jobs: list[str] = []
    for line in contents.splitlines():
        line_stripped = line.strip()
        if "REQUIRED_JOBS=(" in line_stripped:
            required_block_started = True
            continue
        if required_block_started:
            if ")" in line_stripped:
                required_block_started = False
            else:
                required_jobs.append(line_stripped.strip('"'))
            continue
        if "ADVISORY_JOBS=(" in line_stripped:
            advisory_block_started = True
            continue
        if advisory_block_started:
            if ")" in line_stripped:
                advisory_block_started = False
                continue
            advisory_jobs.append(line_stripped.strip('"'))

    assert "frontend-build" in [job.split(":")[0] for job in required_jobs]
    assert "frontend-build" not in [job.split(":")[0] for job in advisory_jobs]
    assert "Advisory: the integration suite has pre-existing failures on main" not in contents


def test_core_coherence_and_modules_jobs_are_required_gates_in_ci_workflow() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001 (EPIC-TEST-DEBT)."""
    repo_root = Path(__file__).resolve().parents[4]
    contents = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")

    import yaml

    jobs = yaml.safe_load(contents)["jobs"]
    for job_name, suite in (
        ("backend-core", "tests/core"),
        ("backend-coherence", "tests/coherence"),
        ("backend-modules", 'tests/modules -m "not requires_services and not alembic_schema"'),
    ):
        assert job_name in jobs
        assert jobs[job_name]["needs"] == "detect-changes"
        assert jobs[job_name]["env"]["C2PRO_AI_MOCK"] == "1"
        assert any(suite in step.get("run", "") for step in jobs[job_name]["steps"])
        assert job_name in jobs["ci-status"]["needs"]

    assert '"backend-core:$RESULT_BACKEND_CORE"' in contents
    assert '"backend-coherence:$RESULT_BACKEND_COHERENCE"' in contents
    assert '"backend-modules:$RESULT_BACKEND_MODULES"' in contents


def test_backend_lint_has_no_up042_baseline_exemption() -> None:
    """Test Suite ID: TS-CI-BACKEND-GUARDS-001 (TASK-V3-P0-04)."""
    repo_root = Path(__file__).resolve().parents[4]
    workflow = (repo_root / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    pyproject = tomllib.loads(
        (repo_root / "apps" / "api" / "pyproject.toml").read_text(encoding="utf-8")
    )

    ignored_rules = pyproject["tool"]["ruff"]["lint"].get("ignore", [])
    assert "UP042" not in ignored_rules
    assert "python -m ruff check ." in workflow
    assert '"backend-lint:$RESULT_BACKEND_LINT"' in workflow
    assert "UP042 ignored pending TASK-DEV-030" not in workflow


def test_root_manifest_has_real_private_workspace_contract() -> None:
    """C2PRO-DEV-15: root package metadata must be truthful for a private workspace."""

    repo_root = Path(__file__).resolve().parents[4]
    manifest = json.loads((repo_root / "package.json").read_text(encoding="utf-8"))

    assert manifest["private"] is True
    assert manifest["license"] == "UNLICENSED"
    assert "main" not in manifest
    assert manifest["scripts"]["test"] == "pnpm --filter c2pro-web test:all"

    readme = (repo_root / "README.md").read_text(encoding="utf-8")
    assert "License: Proprietary" in readme
    assert "](LICENSE)" not in readme


def test_live_backend_entrypoint_has_no_utf8_mojibake() -> None:
    """C2PRO-DEV-15: current live backend source must stay UTF-8 clean."""

    repo_root = Path(__file__).resolve().parents[4]
    contents = (repo_root / "apps" / "api" / "src" / "main.py").read_text(encoding="utf-8")

    for marker in ("Ã", "Â", "â€", "ðŸ"):
        assert marker not in contents


def test_legacy_api_root_test_runner_is_removed() -> None:
    """C2PRO-DEV-15: pytest is canonical; unused self-installing root runner is debris."""

    repo_root = Path(__file__).resolve().parents[4]
    assert not (repo_root / "apps" / "api" / "test.py").exists()


def test_migrated_integrity_database_is_separate_from_mutable_test_fixtures() -> None:
    import yaml

    repo_root = Path(__file__).resolve().parents[4]
    workflow = yaml.safe_load((repo_root / ".github" / "workflows" / "ci.yml").read_text())
    job = workflow["jobs"]["backend-migrations"]
    steps = {step["name"]: step for step in job["steps"]}
    setup = steps["Prepare migrated-schema integrity database"]
    check = steps["Migrated-schema integrity tests (IR-6, ADR-025)"]
    from urllib.parse import urlsplit

    dsn = setup["env"]["MIGRATED_INTEGRITY_DSN"]
    scratch = check["env"]["C2PRO_MIGRATION_SCRATCH_DSN"]
    mutable = check["env"]["TEST_DATABASE_URL"]
    assert check["env"]["DATABASE_URL"] == mutable
    assert len({urlsplit(value).path for value in (dsn, scratch, mutable)}) == 3
    assert list(steps).index(setup["name"]) < list(steps).index(check["name"])
    assert "CREATE DATABASE c2pro_migrated_schema_test" in setup["run"]
    assert (
        'DATABASE_URL="$MIGRATED_INTEGRITY_DSN" TEST_DATABASE_URL="$MIGRATED_INTEGRITY_DSN"'
        in setup["run"]
    )
    assert "python -m alembic upgrade head" in setup["run"]
    assert dsn.endswith("/c2pro_migrated_schema_test")
    assert check["env"]["C2PRO_MIGRATED_TEST_DSN"] == dsn
    assert check["env"]["C2PRO_MIGRATION_SCRATCH_DSN"] != dsn
    assert check["env"]["C2PRO_REQUIRE_MIGRATED_TEST_DSN"] == "1"
    assert "tests/integration/persistence tests/integration/product_control" in check["run"]
    assert "--junit-xml=migrated-schema-integrity.xml" in check["run"]
    results = steps["Upload migrated-schema integrity results"]
    assert results["with"]["path"] == "apps/api/migrated-schema-integrity.xml"
    assert results["with"]["if-no-files-found"] == "error"
    assert "backend-migrations" in workflow["jobs"]["ci-status"]["needs"]

    integration = workflow["jobs"]["backend-integration"]
    steps = {step["name"]: step for step in integration["steps"]}
    setup = steps["Prepare migrated-schema database for PQ1054"]
    pq1054 = steps["PQ1054 real PostgreSQL and psql regression (no skips)"]
    pq1054_dsn = setup["env"]["MIGRATED_INTEGRITY_DSN"]
    assert list(steps).index(setup["name"]) < list(steps).index(pq1054["name"])
    assert "python -m alembic upgrade head" in setup["run"]
    assert pq1054["env"]["C2PRO_MIGRATED_TEST_DSN"] == pq1054_dsn
    assert urlsplit(pq1054_dsn).path != urlsplit(integration["env"]["TEST_DATABASE_URL"]).path

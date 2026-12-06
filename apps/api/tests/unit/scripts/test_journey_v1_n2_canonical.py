"""B0 private exact-source export, using the existing canonical N2 node."""

from __future__ import annotations

import json
import tempfile
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

import pytest

from scripts.journey_v1_n2_export import REPO_ROOT, export_private_n2_run
from src.analysis.adapters.graph.nodes_extended import pii_anonymizer_node
from src.analysis.domain.n4_source_windows import plan_n4_source_windows


@pytest.fixture
def private_tmp():
    """CI --basetemp can be inside the repo; never weaken the export gate."""
    with tempfile.TemporaryDirectory(prefix="jv1-b0-canonical-", dir="/tmp") as directory:
        yield Path(directory).resolve()


def _state(original: str) -> dict:
    scope = {
        key: str(uuid4())
        for key in ("tenant_id", "project_id", "document_id", "document_revision_id")
    }
    revision = scope["document_revision_id"]
    digest = sha256(original.encode("utf-8")).hexdigest()
    common = {
        "revision_id": revision, "blob_hash": "a" * 64, "parsed_text_sha256": digest,
        "source_pages": 1, "status": "OBSERVED_ONLY",
    }
    span = {"page": 1, "start_offset": 0, "end_offset": len(original)}
    return {
        **scope, "document_text": original, "messages": [], "node_results": [],
        "n4_source_identity": {
            **scope, "revision_id": revision, "blob_hash": "a" * 64,
            "parsed_text_sha256": digest, "source_kind": "REVISION_PINNED_PARSER_TEXT",
            "parser_origin": "pdf_file_parser", "parser_coverage_status": "UNVERIFIED",
            "original_document_completeness_certified": False,
            "a9_physical_page_map": {
                **common, "schema_version": "a11-a9-physical-page-map-v1",
                "source_kind": "PDF_PHYSICAL_PAGE_OBSERVATION",
                "original_document_completeness_certified": False,
                "spans": [span], "excluded_pages": [],
            },
            "physical_page_lineage": {
                **common, "origin": "pdf_file_parser",
                "pages": [{"page": 1, "status": "NATIVE_TEXT"}],
                "spans": [{**span, "method": "NATIVE", "page_verified": True}],
            },
        },
    }


async def _canonical_fixture(*, redacted: bool) -> tuple[dict, dict]:
    source = "Synthetic EPC price EUR 100.\r\nＡ"
    if redacted:
        source += " Fictional contact test@example.test."
    state = await pii_anonymizer_node(_state(source))
    run_id = str(uuid4())
    windows = plan_n4_source_windows(state["anonymized_text"], revision_id=state["document_revision_id"])
    digest = windows[0].source_sha256
    pin = {key: state[key] for key in ("tenant_id", "project_id", "document_id", "document_revision_id")}
    pin.update(run_id=run_id, source_sha256=digest)
    state["n4_incremental_run_id"] = run_id
    state["n4_coverage"] = {"run_id": run_id, "source_sha256": digest}
    return state, pin


@pytest.mark.asyncio
@pytest.mark.parametrize("redacted", [False, True])
async def test_exact_canonical_export_with_n2_and_n4_hash(private_tmp, redacted):
    state, pin = await _canonical_fixture(redacted=redacted)
    path = export_private_n2_run(state, pin, contract_alias="C2", export_root=private_tmp)
    assert path == private_tmp / "C2.json"
    assert path.stat().st_mode & 0o777 == 0o600
    payload = json.loads(path.read_text(encoding="utf-8"))
    assert payload["text"] == state["anonymized_text"]
    assert "\r\nＡ" in payload["text"]  # never NFKC or newline normalization
    assert payload["source_sha256"] == payload["projection_sha256"] == pin["source_sha256"]
    assert payload["run_id"] == pin["run_id"]
    assert payload["document_revision_id"] == pin["document_revision_id"]
    if redacted:
        assert "[REDACTED]" in payload["text"]
        assert "test@example.test" not in path.read_text(encoding="utf-8")
        assert payload["page_count"] is None and payload["spans"] == []
        assert payload["page_map_status"] == "PAGE_UNRESOLVED"
    else:
        assert payload["page_count"] == 1
        assert payload["spans"] == [{"page": 1, "start_offset": 0, "end_offset": len(payload["text"])}]
    with pytest.raises(FileExistsError):
        export_private_n2_run(state, pin, contract_alias="C2", export_root=private_tmp)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", [
    "missing_n2", "empty_projection", "raw_fallback", "normalized", "tenant",
    "project", "document", "revision", "run", "sha", "coverage", "identity",
    "public_alias", "traversal", "repo_root", "malformed_map",
])
async def test_canonical_gate_negative(private_tmp, case):
    state, pin = await _canonical_fixture(redacted=case != "malformed_map")
    alias = "C3"
    root = private_tmp
    if case == "missing_n2":
        state["pii_anonymization_complete"] = False
    elif case == "empty_projection":
        state["anonymized_text"] = ""
    elif case == "raw_fallback":
        state["anonymized_text"] = state["document_text"]
    elif case == "normalized":
        state["anonymized_text"] = state["anonymized_text"].replace("Ａ", "A")
    elif case in {"tenant", "project", "document"}:
        pin[f"{case}_id"] = str(uuid4())
    elif case == "revision":
        pin["document_revision_id"] = str(uuid4())
    elif case == "run":
        pin["run_id"] = str(uuid4())
    elif case == "sha":
        pin["source_sha256"] = "0" * 64
    elif case == "coverage":
        state.pop("n4_coverage")
    elif case == "identity":
        state["n4_source_identity"]["parsed_text_sha256"] = "0" * 64
    elif case == "public_alias":
        alias = "C1"
    elif case == "traversal":
        alias = "../C3"
    elif case == "repo_root":
        root = REPO_ROOT
    elif case == "malformed_map":
        # A malformed or incompatible map may not fabricate a page; the
        # canonical projection is still exact and exportable without pages.
        state["n4_source_identity"]["a9_physical_page_map"]["spans"][0]["end_offset"] = 99999
        path = export_private_n2_run(state, pin, contract_alias=alias, export_root=root)
        assert json.loads(path.read_text(encoding="utf-8"))["spans"] == []
        return
    with pytest.raises(ValueError):
        export_private_n2_run(state, pin, contract_alias=alias, export_root=root)
    assert not list(private_tmp.iterdir())


@pytest.mark.asyncio
async def test_canonical_output_refuses_existing_symlink(private_tmp):
    state, pin = await _canonical_fixture(redacted=True)
    target = private_tmp / "C4.json"
    outside = private_tmp / "untouched.json"
    target.symlink_to(outside)
    with pytest.raises(OSError):
        export_private_n2_run(state, pin, contract_alias="C4", export_root=private_tmp)
    assert not outside.exists()

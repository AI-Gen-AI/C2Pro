"""TS-UD-HEALTH-B10-005: validate B10 upstream fixture shapes from exact local Git objects.

The commit objects must be available locally. This command neither fetches
sources nor registers adapters. Use overrides to verify a merged descendant.
"""

import argparse
import json
import re
import subprocess
from pathlib import Path
from typing import Any

import yaml
from jsonschema_rs import Draft202012Validator

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = ROOT / "apps/api/tests/unit/health/fixtures/b10_source_contracts.json"
MODELS = {
    "deadlines": "ContractDeadlineListResponse",
    "budget": "BudgetForecastSummary",
}
SHA = re.compile(r"[0-9a-f]{40}")
SCHEMA_PREFIX = "#/components/schemas/"


def restrict_object_shapes(node: Any) -> set[str]:
    """Require exactly the known keys and follow only local component references."""
    if isinstance(node, list):
        return {key for item in node for key in restrict_object_shapes(item)}
    if not isinstance(node, dict):
        return set()
    ref = node.get("$ref")
    if ref is not None:
        if not isinstance(ref, str) or not ref.startswith(SCHEMA_PREFIX):
            raise ValueError("Unexpected non-component schema reference")
        return {ref.removeprefix(SCHEMA_PREFIX)}
    if "properties" in node:
        node.setdefault("additionalProperties", False)
    return {key for value in node.values() for key in restrict_object_shapes(value)}


def read_schema(commit: str, root_model: str) -> dict[str, Any]:
    if SHA.fullmatch(commit) is None:
        raise ValueError("Supply a full lowercase Git commit SHA")
    source = subprocess.check_output(
        ["git", "show", f"{commit}:docs/api/openapi.yaml"],
        cwd=ROOT,
        text=True,
        timeout=15,
    )
    models = yaml.safe_load(source)["components"]["schemas"]
    pending = {root_model}
    selected: dict[str, Any] = {}
    while pending:
        name = pending.pop()
        selected[name] = models[name]
        pending.update(restrict_object_shapes(selected[name]) - set(selected))
    return {
        "$ref": f"{SCHEMA_PREFIX}{root_model}",
        "components": {"schemas": selected},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--deadlines-sha", help="Use another exact Plazos commit already present in Git"
    )
    parser.add_argument(
        "--budget-sha", help="Use another exact Budget commit already present in Git"
    )
    arguments = parser.parse_args()
    data = json.loads(FIXTURES.read_text(encoding="utf-8"))
    for domain, root_model in MODELS.items():
        commit = getattr(arguments, f"{domain}_sha") or data["schema_provenance"][domain]
        validator = Draft202012Validator(
            read_schema(commit, root_model), validate_formats=True, offline=True
        )
        for case, payload in data[domain].items():
            validator.validate(payload)
            print(f"PASS {domain}/{case} in {commit}")


if __name__ == "__main__":
    main()

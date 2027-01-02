"""Build the synthetic golden calibration corpus.

The corpus lives in ``tests/golden/calibration`` and is described by
``tests/golden/calibration/catalogue.json``. Every project in it is synthetic:
names, amounts, durations, stakeholders and clause texts are generated from the
catalogue parameters. No real client document, project or supplier is used.

Usage:
    python scripts/build_golden_dataset.py            # write the corpus
    python scripts/build_golden_dataset.py --check    # validate, write nothing
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

CORPUS_DIR = Path("tests/golden/calibration")
CATALOGUE = CORPUS_DIR / "catalogue.json"

REGION_LABELS = {
    "region_01": "Región Norte",
    "region_02": "Región Sur",
    "region_03": "Región Este",
    "region_04": "Región Oeste",
    "region_05": "Región Centro",
    "region_06": "Región Litoral",
    "region_07": "Región Interior",
    "region_08": "Región Insular",
}

CONTRACT_TEMPLATE = {
    "es": (
        "CONTRATO DE OBRA SINTÉTICO. Proyecto {name} ({region}). El contratista se "
        "compromete a ejecutar el alcance completo descrito en el pliego. El importe de "
        "adjudicación asciende a {total} EUR sin IVA. El plazo de ejecución es de {months} "
        "meses contados desde la firma del acta de replanteo. Documento generado para "
        "pruebas: no corresponde a ningún proyecto real."
    ),
    "en": (
        "SYNTHETIC WORKS CONTRACT. Project {name} ({region}). The contractor shall deliver "
        "the complete scope described in the tender documents. The contract price is "
        "{total} EUR excluding VAT. The execution period is {months} months from the "
        "signing of the site handover. Generated test document: it does not describe any "
        "real project."
    ),
    "pt": (
        "CONTRATO DE OBRA SINTÉTICO. Projeto {name} ({region}). O contratado assume a "
        "execução do escopo completo descrito no caderno de encargos. O valor do contrato "
        "é de {total} EUR sem IVA. O prazo de execução é de {months} meses a contar da "
        "assinatura do auto de consignação. Documento gerado para testes: não corresponde "
        "a nenhum projeto real."
    ),
}

RISK_TEMPLATE = {
    "es": (
        "INFORME DE RIESGOS SINTÉTICO - {name}. Se identifican riesgos de aprovisionamiento "
        "que podrían ampliar el plazo hasta {forecast} meses. El desvío de coste estimado "
        "es de {overrun} EUR."
    ),
    "en": (
        "SYNTHETIC RISK REPORT - {name}. Supply risks are identified that could extend the "
        "schedule to {forecast} months. The estimated cost overrun is {overrun} EUR."
    ),
    "pt": (
        "RELATÓRIO DE RISCOS SINTÉTICO - {name}. Identificam-se riscos de aprovisionamento "
        "que poderiam ampliar o prazo até {forecast} meses. O desvio de custo estimado é de "
        "{overrun} EUR."
    ),
}

CLAUSE_TEMPLATE = {
    "es": {
        "scope": "El contratista ejecutará el alcance completo del proyecto {name} según el pliego sintético.",
        "deadline": "El plazo de ejecución es de {months} meses desde el acta de replanteo.",
        "penalty": "Cada mes de retraso genera una penalización del {penalty_pct} % del importe del contrato.",
        "payment": "El pago se realiza contra certificaciones mensuales aprobadas por la dirección facultativa.",
        "guarantee": "Se exige una garantía definitiva del 5 % del importe de adjudicación.",
    },
    "en": {
        "scope": "The contractor shall execute the full scope of project {name} per the synthetic tender documents.",
        "deadline": "The execution period is {months} months from the site handover.",
        "penalty": "Each month of delay carries a penalty of {penalty_pct} % of the contract price.",
        "payment": "Payment is made against monthly certificates approved by the engineer.",
        "guarantee": "A performance bond of 5 % of the contract price is required.",
    },
    "pt": {
        "scope": "O contratado executará o escopo completo do projeto {name} conforme o caderno sintético.",
        "deadline": "O prazo de execução é de {months} meses a contar do auto de consignação.",
        "penalty": "Cada mês de atraso gera uma penalização de {penalty_pct} % do valor do contrato.",
        "payment": "O pagamento é feito contra autos mensais aprovados pela fiscalização.",
        "guarantee": "É exigida uma garantia definitiva de 5 % do valor do contrato.",
    },
}

GAP_LABEL = {
    "normal_margin": {
        "es": "margen normal", "en": "normal margin", "pt": "margem normal",
    },
    "incoherence": {
        "es": "incoherencia entre contrato y presupuesto",
        "en": "contract and budget inconsistency",
        "pt": "incoerência entre contrato e orçamento",
    },
}

GAP_REASON = {
    "es": "Diferencia sintética entre contrato y presupuesto: {gap}.",
    "en": "Synthetic difference between contract and budget: {gap}.",
    "pt": "Diferença sintética entre contrato e orçamento: {gap}.",
}

ALERT_TEMPLATE = {
    "es": (
        "Incoherencia sintética: el contrato fija {months} meses y el informe de riesgos "
        "amplía el plazo hasta {forecast} meses."
    ),
    "en": (
        "Synthetic inconsistency: the contract sets {months} months while the risk report "
        "extends the schedule to {forecast} months."
    ),
    "pt": (
        "Incoerência sintética: o contrato fixa {months} meses e o relatório de riscos "
        "amplia o prazo até {forecast} meses."
    ),
}


def _money(value: float) -> str:
    return f"{value:,.2f}"


def _clause_code(kind: str, index: int) -> str:
    return f"CL-{kind.upper()}-{index:02d}"


def apply_patch(project: dict[str, Any], patch: list[dict[str, Any]]) -> None:
    """Apply catalogue patches: extra fields some projects carry.

    A patch path looks like ``input_documents.budget_summary.vat_included_eur``
    or ``expected_output.clauses[0].metadata.power_kw``.
    """
    for item in patch:
        node: Any = project
        parts = item["path"].split(".")
        for raw in parts[:-1]:
            name, _, index = raw.partition("[")
            node = node[name]
            if index:
                node = node[int(index.rstrip("]"))]
        last = parts[-1]
        name, _, index = last.partition("[")
        if index:
            node[name][int(index.rstrip("]"))] = item["value"]
        else:
            node[name] = item["value"]


def render_project(entry: dict[str, Any]) -> dict[str, Any]:
    """Render one synthetic project from its catalogue entry."""
    lang = entry["language"]
    region = REGION_LABELS[entry["region"]]
    months = entry["months"]
    forecast = entry["forecast_months"]
    total = entry["contract_total"]
    budget = entry["budget_total"]
    name = entry["name"]

    project: dict[str, Any] = {
        "project_metadata": {
            "id": entry["id"],
            "name": name,
            "type": entry["type"],
            "complexity": entry["complexity"],
            "language": lang,
        },
        "input_documents": {
            "contract_text": CONTRACT_TEMPLATE[lang].format(
                name=name, region=region, total=_money(total), months=months
            ),
        },
        "expected_output": {
            "expert_score": entry["scores"]["expert_score"],
            "per_category_scores": {
                "QUALITY": entry["scores"]["QUALITY"],
                "TIME": entry["scores"]["TIME"],
                "TECHNICAL": entry["scores"]["TECHNICAL"],
                "SCOPE": entry["scores"]["SCOPE"],
                "BUDGET": entry["scores"]["BUDGET"],
                "LEGAL": entry["scores"]["LEGAL"],
            },
        },
    }

    documents = project["input_documents"]

    if entry["shape"].get("risk_analysis_text"):
        documents["risk_analysis_text"] = RISK_TEMPLATE[lang].format(
            name=name,
            forecast=forecast,
            overrun=_money(round(total * entry["overrun_ratio"], 2)),
        )

    if entry["shape"].get("schedule_summary"):
        schedule: dict[str, Any] = {}
        for key in entry["schedule_keys"]:
            if key == "contract_duration_months":
                schedule[key] = months
            elif key == "forecast_duration_months":
                schedule[key] = forecast
            elif key == "execution_period_months":
                schedule[key] = months
            elif key == "total_period_months":
                schedule[key] = entry["total_months"]
            elif key == "duration_months":
                schedule[key] = months
            else:
                schedule[key] = entry["schedule_extras"][key]
        documents["schedule_summary"] = schedule

    budget_summary: dict[str, Any] = {
        "contract_total": total,
        "budget_total": budget,
        "currency": entry["currency"],
        "budget_gap_classification": entry["gap_classification"],
        "budget_gap_reason": GAP_REASON[lang].format(
            gap=GAP_LABEL.get(entry["gap_classification"], {}).get(
                lang, entry["gap_classification"]
            )
        ),
    }
    if entry["shape"].get("line_items"):
        budget_summary["line_items"] = [
            {"name": item["name"], "cost": item["cost"]} for item in entry["line_items"]
        ]
    if entry["shape"].get("total_value"):
        budget_summary["total_value"] = budget
    budget_summary.update(entry.get("budget_extras", {}))
    documents["budget_summary"] = budget_summary

    expected = project["expected_output"]

    if entry["shape"].get("clauses"):
        clauses = []
        for index, kind in enumerate(entry["clause_types"], start=1):
            text = CLAUSE_TEMPLATE[lang].get(kind, CLAUSE_TEMPLATE[lang]["scope"]).format(
                name=name, months=months, penalty_pct=entry["penalty_pct"]
            )
            metadata: dict[str, Any] = {}
            if entry["shape"].get("clause_metadata_location"):
                metadata["location"] = region
            if kind == "deadline":
                metadata["duration_months"] = months
            metadata.update(entry.get("clause_metadata_extras", {}).get(str(index), {}))
            clause: dict[str, Any] = {
                "clause_code": _clause_code(kind, index),
                "type": kind,
                "text": text,
            }
            if metadata:
                clause["metadata"] = metadata
            clauses.append(clause)
        expected["clauses"] = clauses

    if entry["shape"].get("stakeholders"):
        expected["stakeholders"] = [
            {
                "name": f"Rol sintético {index:02d}",
                "mention": entry["stakeholder_mentions"][index - 1],
                "role": entry["stakeholder_roles"][index - 1],
                "quadrant": entry["stakeholder_quadrants"][index - 1],
            }
            for index in range(1, entry["stakeholder_count"] + 1)
        ]

    if entry["shape"].get("coherence_alerts"):
        alerts = []
        for alert in entry["alerts"]:
            item: dict[str, Any] = {
                "rule_id": alert["rule_id"],
                "severity": alert["severity"],
                "category": alert["category"],
                "description": ALERT_TEMPLATE[lang].format(
                    months=months, forecast=forecast
                ),
                "evidence_verified": alert["evidence_verified"],
            }
            if alert.get("evidence"):
                item["evidence"] = {
                    "doc": alert["evidence"]["doc"],
                    "contract_value": _money(total),
                    "other_value": _money(round(total * entry["overrun_ratio"], 2)),
                }
            if alert.get("conflicting_elements"):
                item["conflicting_elements"] = [
                    {"source": "contract_text", "identifier": str(months)},
                    {"source": "risk_analysis_text", "identifier": str(forecast)},
                ]
            alerts.append(item)
        expected["coherence_alerts"] = alerts

    apply_patch(project, entry.get("patch", []))
    return project


def load_catalogue(path: Path = CATALOGUE) -> list[dict[str, Any]]:
    return json.loads(path.read_text(encoding="utf-8"))


def corpus_path(entry: dict[str, Any], root: Path = CORPUS_DIR) -> Path:
    return root / entry["region"] / entry["file"]


def write_corpus(entries: list[dict[str, Any]], root: Path = CORPUS_DIR) -> int:
    written = 0
    for entry in entries:
        path = corpus_path(entry, root)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(render_project(entry), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        written += 1
    return written


def check(entries: list[dict[str, Any]], root: Path = CORPUS_DIR) -> list[str]:
    problems: list[str] = []
    for entry in entries:
        path = corpus_path(entry, root)
        if not path.exists():
            problems.append(f"missing: {path}")
            continue
        on_disk = json.loads(path.read_text(encoding="utf-8"))
        if on_disk != render_project(entry):
            problems.append(f"out of date: {path}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--catalogue", type=Path, default=CATALOGUE)
    parser.add_argument("--out", type=Path, default=CORPUS_DIR)
    parser.add_argument(
        "--check",
        action="store_true",
        help="validate the corpus against the catalogue without writing",
    )
    args = parser.parse_args()

    entries = load_catalogue(args.catalogue)
    if args.check:
        problems = check(entries, args.out)
        for problem in problems:
            print(problem)
        print(f"{len(entries) - len(problems)}/{len(entries)} projects match the catalogue")
        return 1 if problems else 0

    written = write_corpus(entries, args.out)
    print(f"wrote {written} synthetic projects to {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

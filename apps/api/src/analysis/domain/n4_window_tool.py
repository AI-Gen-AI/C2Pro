"""Single schema for the N4 v2 forced record_window_findings tool."""
from src.analysis.domain.n4_compact_window_response import EPC_CONTROL_DIMENSIONS

RECORD_WINDOW_FINDINGS_TOOL = {
    "name": "record_window_findings",
    "description": "Record all candidates and every examined clause.",
    "input_schema": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "window_examined": {"type": "boolean"},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": [
                        "title", "category", "risk_reason", "source_quote",
                        "supporting_quotes", "severity_proposed", "epc_control_id",
                    ],
                    "properties": {
                        "title": {"type": "string"},
                        "category": {"type": "string", "enum": [
                            "LEGAL", "TIME", "BUDGET", "TECHNICAL",
                            "SCOPE", "QUALITY",
                        ]},
                        "risk_reason": {"type": "string"},
                        "source_quote": {"type": "string", "maxLength": 1200},
                        "supporting_quotes": {"type": "array", "maxItems": 2,
                                              "items": {"type": "string"}},
                        "severity_proposed": {"type": "string",
                                              "enum": ["CRITICAL", "HIGH", "MEDIUM", "LOW"]},
                        "epc_control_id": {
                            "type": ["string", "null"],
                            "enum": [*EPC_CONTROL_DIMENSIONS, None],
                        },
                        "clause_ref": {"type": ["string", "null"]},
                        "impact": {"type": ["string", "null"]},
                    },
                },
            },
            "examined_clauses": {"type": "array", "items": {
                "type": "object",
                "required": ["clause_ref", "examined", "has_risk"],
                "properties": {
                    "clause_ref": {"type": "string"},
                    "examined": {"type": "boolean"},
                    "has_risk": {"type": "boolean"},
                },
            }},
            "outstanding_references": {"type": "array",
                                       "items": {"type": "string"}},
        },
        "required": [
            "window_examined", "findings",
            "examined_clauses", "outstanding_references",
        ],
    },
}

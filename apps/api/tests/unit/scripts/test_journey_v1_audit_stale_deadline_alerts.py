from argparse import ArgumentTypeError
from datetime import UTC, datetime
from unittest.mock import MagicMock
from uuid import UUID

import pytest

from scripts import journey_v1_audit_stale_deadline_alerts as audit


@pytest.mark.parametrize(
    ("quote", "reason"),
    [
        ("La garantía vence el 30 de junio de 2027.", "garantia"),
        ("Tender submissions close on June 30, 2027.", "oferta"),
        ("Se abonará la penalización por retraso el 30 de junio de 2027.", "penalizacion"),
        (
            "Las obras se entregaron y fue completada la instalación el 30 de junio de 2027.",
            "hecho_pasado",
        ),
    ],
)
def test_recommends_review_for_the_four_pre_fix_categories(quote, reason):
    assert audit.classify(quote, "2027-06-30", False) == (
        "proponer_revision_para_limpieza",
        [reason],
    )


def test_keeps_overdue_obligation_even_with_unrelated_excluded_sentence():
    quote = "Delivery due on June 30, 2025. La garantía vence el 30 de junio de 2027."
    assert audit.classify(quote, "2025-06-30", False) == ("conservar", ["obligacion_reconocida"])
    assert audit.classify(quote, "2027-06-30", False) == ("revisar", ["otra_obligacion_en_la_cita"])


@pytest.mark.parametrize(
    ("quote", "due", "retired", "decision", "reason"),
    [
        (None, "2027-06-30", False, "revisar", "sin_cita_guardada"),
        ("La garantía vence pronto.", None, False, "revisar", "sin_fecha_guardada"),
        ("La garantía vence pronto.", "x", False, "revisar", "fecha_guardada_invalida"),
        (
            "La garantía vence el 30 de junio de 2027.",
            "2027-06-30",
            True,
            "ya_retirada",
            "proyeccion_retirada",
        ),
    ],
)
def test_ambiguous_data_or_retirement_are_not_cleanup_candidates(
    quote, due, retired, decision, reason
):
    assert audit.classify(quote, due, retired) == (decision, [reason])


def test_cutoff_is_explicit_and_timezone_aware():
    with pytest.raises(ArgumentTypeError):
        audit.cutoff_at("2026-12-23T18:00:00")
    assert audit.cutoff_at("2026-12-23T18:00:00+01:00") == datetime(2026, 12, 23, 17, tzinfo=UTC)


def mock_db(monkeypatch):
    connect = MagicMock()
    conn = connect.return_value.__enter__.return_value
    cursor = conn.cursor.return_value.__enter__.return_value
    cursor.fetchone.return_value = {"id": UUID(int=2)}
    monkeypatch.setattr(audit.psycopg, "connect", connect)
    return conn, cursor


def test_pins_scope_sets_read_only_and_never_returns_the_quote(monkeypatch):
    conn, cursor = mock_db(monkeypatch)
    tenant, project, alert = UUID(int=1), UUID(int=2), UUID(int=3)
    cutoff = datetime(2026, 12, 23, tzinfo=UTC)
    quote = "La garantía vence el 30 de junio de 2027."
    cursor.fetchall.return_value = [
        {
            "id": alert,
            "deadline_id": alert,
            "created_at": datetime(2026, 12, 22),
            "status": "open",
            "source_clause_id": None,
            "retired": False,
            "quote": quote,
            "due_date": "2027-06-30",
        }
    ]
    report = audit.audit("unused-dsn", tenant, project, cutoff)
    assert conn.read_only is True
    assert cursor.execute.call_args_list[-1].args == (
        audit.ALERTS_SQL,
        (tenant, project, "contract_deadline", cutoff.replace(tzinfo=None), audit.MAX_ROWS + 1),
    )
    assert report["por_propuesta"] == {"proponer_revision_para_limpieza": 1}
    assert report["alertas"][0]["alerta_id"] == str(alert)
    assert quote not in str(report)
    assert "unused-dsn" not in str(report)


def test_fails_closed_for_wrong_scope_and_truncation(monkeypatch):
    _, cursor = mock_db(monkeypatch)
    cutoff = datetime(2026, 12, 23, tzinfo=UTC)
    cursor.fetchone.return_value = None
    with pytest.raises(audit.AuditError, match="ámbito"):
        audit.audit("unused", UUID(int=1), UUID(int=2), cutoff)
    cursor.fetchall.assert_not_called()
    cursor.fetchone.return_value = {"id": UUID(int=2)}
    monkeypatch.setattr(audit, "MAX_ROWS", 1)
    cursor.fetchall.return_value = [{}, {}]
    with pytest.raises(audit.AuditError, match="informe parcial"):
        audit.audit("unused", UUID(int=1), UUID(int=2), cutoff)

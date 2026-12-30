"""La clave de feedback es una lista cerrada: lo que no está aprobado no sale del sistema."""

import pytest
from pydantic import ValidationError

from src.ai_feedback.schemas import AIFeedbackCreate, FEEDBACK_KEYS


@pytest.mark.parametrize("key", sorted(FEEDBACK_KEYS))
def test_las_claves_aprobadas_se_aceptan(key):
    assert AIFeedbackCreate(trace_id="trace-1", key=key).key == key


@pytest.mark.parametrize("key", ["", "  ", "USER_FEEDBACK", "clave inventada", "comentario libre"])
def test_cualquier_otra_clave_se_rechaza(key):
    with pytest.raises(ValidationError):
        AIFeedbackCreate(trace_id="trace-1", key=key)


def test_la_clave_por_defecto_es_una_de_las_aprobadas():
    assert AIFeedbackCreate(trace_id="trace-1").key in FEEDBACK_KEYS

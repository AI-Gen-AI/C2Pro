"""La clave de la puntuación la pone quien llama, no el cliente."""

from __future__ import annotations

from unittest.mock import Mock
from uuid import uuid4

from src.core.ai.langsmith_client import LangSmithClient


def test_create_feedback_forwards_the_callers_key():
    client = LangSmithClient(project_name="test", enabled=True)
    # El cliente real solo existe con clave y trazas activadas: aquí se pone a mano.
    client._client = Mock()
    run_id = str(uuid4())

    client.create_feedback(run_id=run_id, key="user_score", score=0.5)

    client._client.create_feedback.assert_called_once()
    assert client._client.create_feedback.call_args.kwargs["key"] == "user_score"


def test_create_feedback_rejects_a_run_id_that_is_not_a_uuid():
    client = LangSmithClient(project_name="test", enabled=True)
    client._client = Mock()

    client.create_feedback(run_id="no-es-un-uuid", key="user_score", score=0.5)

    client._client.create_feedback.assert_not_called()

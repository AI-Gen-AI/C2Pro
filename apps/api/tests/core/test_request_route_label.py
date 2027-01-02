"""The telemetry label must never carry text the client chose.

A 404 keeps whatever the client wrote in the path, and the telemetry is
published in a public report, so only the framework's route template (or a fixed
label) may reach it.
"""

from __future__ import annotations

from types import SimpleNamespace

from src.core.middleware.request_logging import UNMATCHED_ROUTE_LABEL, route_label


def test_a_matched_route_is_labelled_with_its_template() -> None:
    request = SimpleNamespace(
        scope={"route": SimpleNamespace(path="/api/v1/projects/{project_id}/documents")}
    )

    assert route_label(request) == "/api/v1/projects/{project_id}/documents"


def test_a_request_without_a_matched_route_gets_the_fixed_label() -> None:
    request = SimpleNamespace(scope={})

    assert route_label(request) == UNMATCHED_ROUTE_LABEL


def test_free_text_the_client_sent_never_reaches_the_label() -> None:
    request = SimpleNamespace(
        scope={},
        url=SimpleNamespace(path="/api/v1/algo/persona@example.com"),
    )

    assert route_label(request) == UNMATCHED_ROUTE_LABEL
    assert "persona@example.com" not in route_label(request)


def test_a_route_without_a_usable_template_falls_back_to_the_fixed_label() -> None:
    request = SimpleNamespace(scope={"route": SimpleNamespace(path="sin-plantilla")})

    assert route_label(request) == UNMATCHED_ROUTE_LABEL

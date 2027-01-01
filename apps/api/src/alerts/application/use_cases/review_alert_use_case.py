"""
Review Alert Use Case.

Use case for reviewing (approve/reject) alerts.
Refers to Suite ID: TS-BUG-ALRT-IMPORT-001.
"""
from __future__ import annotations

from collections.abc import Awaitable, Callable
from uuid import UUID

from src.alerts.application.dtos import AlertResponse
from src.alerts.application.mappers import AlertMapper
from src.alerts.application.ports.alert_repository import IAlertRepository
from src.alerts.domain.contract_deadline import require_generic_alert
from src.alerts.domain.models import Alert

PreReviewHandler = Callable[[UUID, UUID, str], Awaitable[None]]
PostReviewHandler = Callable[[Alert, UUID, str], Awaitable[None]]
SelectiveReviewHandler = Callable[[UUID, UUID, UUID, str, str], Awaitable[AlertResponse | None]]


class AlertNotFoundError(Exception):
    """Raised when alert is not found."""
    pass


class ReviewAlertUseCase:
    def __init__(
        self,
        repository: IAlertRepository,
        pre_review_handler: PreReviewHandler | None = None,
        post_review_handler: PostReviewHandler | None = None,
        selective_review_handler: SelectiveReviewHandler | None = None,
    ) -> None:
        self._repository = repository
        self._pre_review_handler = pre_review_handler
        self._post_review_handler = post_review_handler
        self._selective_review_handler = selective_review_handler

    async def execute(
        self,
        alert_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        decision: str,
        comment: str = "",
    ) -> AlertResponse:
        """Review an alert (approve or reject)."""
        if self._selective_review_handler is not None:
            result = await self._selective_review_handler(alert_id, tenant_id, user_id, decision, comment)
            if result is not None:
                return result
        if self._pre_review_handler is not None:
            await self._pre_review_handler(alert_id, tenant_id, decision)

        alert = await self._repository.get_by_id(alert_id, tenant_id)
        if not alert:
            raise AlertNotFoundError(f"Alert {alert_id} not found")

        from src.analysis.domain.selective_review import marker
        from src.analysis.domain.trust import StaleCandidateError

        if marker(alert.alert_metadata or {}) is not None:
            raise StaleCandidateError("SELECTIVE_INDIVIDUAL_DECISION_REQUIRED")
        require_generic_alert(alert.rule_id)
        alert.apply_review(user_id, decision, comment)
        alert.append_history("reviewed", user_id, decision=decision)

        await self._repository.save(alert)

        if (
            self._post_review_handler is not None
            and decision == "reject"
            and alert.alert_type == "coherence"
            and alert.alert_metadata.get("disposition") == "false_positive"
        ):
            await self._post_review_handler(alert, tenant_id, decision)

        await self._repository.commit()

        return AlertMapper.to_response(alert, tenant_id)

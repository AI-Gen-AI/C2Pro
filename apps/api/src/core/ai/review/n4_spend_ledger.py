"""Door A: reuse N4's existing scope locks, receipts, and window result store.

All transactions are owned here. No graph imports, new tables, or generic
result cache. A caller must hold the live ANALYSIS processing authority.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from decimal import Decimal
from hashlib import sha256
from typing import cast
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from src.analysis.adapters.persistence.n4_incremental_store import (
    ESCROW_REVIEW_REQUIRED,
    GLOBAL_COVERAGE_REASONS,
    GLOBAL_COVERAGE_SNAPSHOT_KEY,
    N4BudgetError,
    N4LedgerError,
    account_call,
    block_window,
    commit_window,
    create_run,
    reserve_call,
    settle_unknown_pessimistically,
)
from src.analysis.domain.n4_source_windows import plan_n4_source_windows
from src.core.processing_authority import ProcessingAuthority, verify_in_transaction

from .contracts import ProviderName, ProviderUsageObservation, ReviewReceipt, ReviewTask
from .spend import N4Findings, ReservationGrant, ReviewBudgetExceeded, SpendRecord

SessionFactory = Callable[[], AsyncSession]
MODEL_UNVERIFIED = "MODEL_UNVERIFIED"
_log = logging.getLogger(__name__)


class N4SpendLedger:
    def __init__(
        self, sessions: SessionFactory, authority: ProcessingAuthority,
        *, model_safe_text: str, period_key: str, inherit_approved_scopes: bool = False,
        per_call_cap_usd: Decimal | None = None,
    ) -> None:
        self.sessions = sessions
        self.authority = authority
        self.period_key = period_key
        self.inherit_approved_scopes = inherit_approved_scopes
        if per_call_cap_usd is not None and (
            not per_call_cap_usd.is_finite() or per_call_cap_usd <= 0
        ):
            raise ValueError("explicit positive review call cap required")
        self.per_call_cap_usd = per_call_cap_usd
        self.source_length = len(model_safe_text)
        self.source_sha = sha256(model_safe_text.encode("utf-8")).hexdigest()
        if not model_safe_text.strip() or authority.revision_id is None:
            raise ValueError("pinned nonempty N2 projection required")

    async def _context(self, session: AsyncSession) -> None:
        await session.execute(
            text("SELECT set_config('app.current_tenant', :tenant, true)"),
            {"tenant": str(self.authority.tenant_id)},
        )
        await verify_in_transaction(session, self.authority)

    async def create_global_run(
        self, *, model_safe_text: str, project_id: UUID,
        config_sha256: str, budget_cap_usd: Decimal,
    ) -> UUID:
        """Register exactly one full-source window via the existing store."""
        if sha256(model_safe_text.encode("utf-8")).hexdigest() != self.source_sha:
            raise ValueError("N2 source differs from the pinned projection")
        windows = plan_n4_source_windows(
            model_safe_text, revision_id=str(self.authority.revision_id),
            max_context_chars=max(200, len(model_safe_text)), overlap_chars=0,
        )
        if len(windows) != 1 or windows[0].context_sha256 != self.source_sha:
            raise N4LedgerError("expected exactly one full-document window")
        async with self.sessions() as session, session.begin():
            await self._context(session)
            return await create_run(
                session, authority=self.authority, project_id=project_id,
                config_sha256=config_sha256, windows=windows, budget_cap_usd=budget_cap_usd,
            )

    def _params(self, task: ReviewTask) -> dict[str, str]:
        if task.document_id != self.authority.document_id:
            raise N4LedgerError("review task document differs from processing authority")
        return {"tenant": str(self.authority.tenant_id), "run": str(task.run_id)}

    async def _validate_run(self, session: AsyncSession, task: ReviewTask) -> None:
        row = (await session.execute(text("""
            SELECT r.document_id, r.document_revision_id, r.generation,
                   r.source_sha256, r.total_windows, w.context_sha256,
                   w.core_start, w.core_end, w.context_start, w.context_end
              FROM public.n4_extraction_runs r
              JOIN public.n4_extraction_windows w USING (tenant_id, run_id)
             WHERE r.tenant_id = CAST(:tenant AS uuid)
               AND r.run_id = CAST(:run AS uuid) AND w.ordinal = 0
        """), self._params(task))).mappings().one_or_none()
        if (
            row is None or str(row["document_id"]) != str(task.document_id)
            or str(row["document_revision_id"]) != str(self.authority.revision_id)
            or int(row["generation"]) != self.authority.generation
            or int(row["total_windows"]) != 1
            or row["source_sha256"] != self.source_sha
            or row["context_sha256"] != self.source_sha
            or (row["core_start"], row["core_end"], row["context_start"], row["context_end"])
               != (0, self.source_length, 0, self.source_length)
        ):
            raise N4LedgerError("review requires a pinned single full-source N4 window")
        # A global N4 run belongs to one task (at most two paid attempts).
        # The processing authority row is already locked by _context.
        existing = (await session.execute(text("""
            SELECT idempotency_key FROM public.n4_usage_reservations
             WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
        """), self._params(task))).scalars().all()
        if any(key not in tuple(task.key(n) for n in task.attempts) for key in existing):
            raise N4LedgerError("global N4 run is already bound to another task")

    async def _lookup(
        self, session: AsyncSession, task: ReviewTask, attempt: int,
    ) -> SpendRecord | None:
        params = {**self._params(task), "key": task.key(attempt)}
        row = (await session.execute(text("""
            SELECT u.reservation_id, u.status, u.reserved_usd, u.spent_usd,
                   u.model_name, u.actual_model_name, u.actual_provider,
                   u.input_tokens, u.output_tokens, u.provider_request_id,
                   w.status AS window_status, w.findings_sha256,
                   w.unresolved_refs, w.blocked_reason
              FROM public.n4_usage_reservations u
              JOIN public.n4_extraction_windows w
                ON w.tenant_id = u.tenant_id AND w.run_id = u.run_id
               AND w.ordinal = u.window_ordinal
             WHERE u.tenant_id = CAST(:tenant AS uuid) AND u.run_id = CAST(:run AS uuid)
               AND u.idempotency_key = :key AND u.window_ordinal = 0
        """), params)).mappings().one_or_none()
        if row is None:
            return None
        if row["model_name"] != task.model:
            raise N4LedgerError("review receipt model mismatch")
        result = None
        if row["status"] == "SETTLED" and row["findings_sha256"] is not None:
            # Only the last attempt may own a committed result.
            later = False
            for n in task.attempts:
                if n > attempt and await session.scalar(text("""
                    SELECT 1 FROM public.n4_usage_reservations
                     WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
                       AND idempotency_key = :retry_key
                """), {**self._params(task), "retry_key": task.key(n)}):
                    later = True
                    break
            if not later:
                rows = (await session.execute(text("""
                    SELECT finding_key, source_refs, claim
                      FROM public.n4_candidate_findings
                     WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
                       AND window_ordinal = 0 ORDER BY finding_key
                """), self._params(task))).mappings().all()
                candidates = tuple(dict(finding) for finding in rows)
                raw_refs = row["unresolved_refs"] or ()
                snapshot = None
                if task.step == "n4-global-coverage":
                    checkpoints = [r[GLOBAL_COVERAGE_SNAPSHOT_KEY] for r in raw_refs
                                   if isinstance(r, dict) and GLOBAL_COVERAGE_SNAPSHOT_KEY in r]
                    if len(checkpoints) != 1 or not isinstance(checkpoints[0], dict):
                        raise N4LedgerError("missing global coverage checkpoint")
                    snapshot = dict(checkpoints[0])
                    digest = sha256(json.dumps(
                        sorted(candidates, key=lambda item: str(item["finding_key"])),
                        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                    ).encode("utf-8")).hexdigest()
                    if snapshot.pop("findings_sha256", None) != digest or digest != row["findings_sha256"]:
                        raise N4LedgerError("global coverage checkpoint digest mismatch")
                result = N4Findings(
                    candidates, tuple(r for r in raw_refs if isinstance(r, str)),
                    row["blocked_reason"], snapshot,
                )
        # A pessimistic settlement without any usage has a legacy synthetic
        # model/provider in the raw row. Do not expose it as an observation.
        unverified = row["blocked_reason"] == MODEL_UNVERIFIED and all(
            row[name] is None for name in ("input_tokens", "output_tokens", "provider_request_id")
        )
        return SpendRecord(
            UUID(str(row["reservation_id"])), params["key"], str(row["status"]),
            Decimal(row["reserved_usd"]),
            None if row["spent_usd"] is None else Decimal(row["spent_usd"]),
            row["blocked_reason"], result,
            ProviderUsageObservation(
                cast(ProviderName, row["actual_provider"]), row["actual_model_name"],
                row["input_tokens"], row["output_tokens"], row["provider_request_id"],
            ) if not unverified and row["actual_provider"] in ("openai", "anthropic", "gemini") else None,
        )

    async def lookup(self, task: ReviewTask, attempt: int) -> SpendRecord | None:
        async with self.sessions() as session, session.begin():
            await self._context(session)
            await self._validate_run(session, task)
            return await self._lookup(session, task, attempt)

    async def reserve(
        self, task: ReviewTask, attempt: int, maximum_usd: Decimal,
    ) -> ReservationGrant:
        try:
            async with self.sessions() as session, session.begin():
                await self._context(session)
                await self._validate_run(session, task)
                old = await self._lookup(session, task, attempt)
                if old is not None:
                    return ReservationGrant(old, True)
                prior = await self._lookup(session, task, 1)
                if attempt == 2 and (
                    prior is None or prior.status != "SETTLED"
                    or prior.blocked_reason != "REVIEW_OUTPUT_TRUNCATED"
                    or prior.findings is not None
                ):
                    raise N4LedgerError("retry requires a settled truncated first attempt")
                recovery_digest = None
                if attempt in (3, 4):
                    if task.step != "n4-global-coverage":
                        raise N4LedgerError("unexpected recovery task")
                    previous = await self._lookup(session, task, 3 if attempt == 4 else 2)
                    if attempt == 3 and previous is None:
                        previous = prior
                    if (
                        previous is None or previous.status != "SETTLED"
                        or previous.blocked_reason not in GLOBAL_COVERAGE_REASONS
                        or previous.findings is None or previous.findings.coverage_snapshot is None
                        or previous.findings.coverage_snapshot.get("finalized")
                        or not previous.findings.coverage_snapshot.get("not_examined")
                    ):
                        raise N4LedgerError("directed recovery requires settled partial page coverage")
                    recovery_digest = sha256(json.dumps(
                        sorted(previous.findings.findings, key=lambda item: str(item["finding_key"])),
                        sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                    ).encode("utf-8")).hexdigest()
                if self.per_call_cap_usd is not None and maximum_usd > self.per_call_cap_usd:
                    raise ReviewBudgetExceeded("global review exceeds configured call cap")
                reservation = await reserve_call(
                    session, authority=self.authority, run_id=task.run_id,
                    window_ordinal=0, idempotency_key=task.key(attempt),
                    provider_model=task.model, estimated_max_usd=maximum_usd,
                    period_key=self.period_key,
                    inherit_approved_scopes=self.inherit_approved_scopes,
                    **({"global_recovery_digest": recovery_digest} if recovery_digest is not None else {}),
                )
                record = await self._lookup(session, task, attempt)
                if record is None or record.reservation_id != reservation.reservation_id:
                    raise N4LedgerError("reservation missing from its own transaction")
                return ReservationGrant(record, reservation.replay)
        except N4BudgetError:
            raise ReviewBudgetExceeded("N4 reservation unavailable") from None

    async def settle(
        self, task: ReviewTask, attempt: int, grant: ReservationGrant,
        *, receipt: ReviewReceipt | None, findings: N4Findings | None = None,
        failure_reason: str | None = None,
        observed_usage: ProviderUsageObservation | None = None,
    ) -> SpendRecord:
        if grant.replay or grant.record.key != task.key(attempt):
            raise N4LedgerError("only the holder of a new reservation may settle")
        if (findings is None) == (failure_reason is None):
            raise ValueError("exactly one findings or failure outcome required")
        if receipt is not None and observed_usage is not None:
            raise N4LedgerError("observed usage is not a priced receipt")
        if receipt is None and findings is not None:
            raise N4LedgerError("findings require a verified receipt")
        if receipt is not None and receipt.model != task.model:
            raise N4LedgerError("unexpected receipt model")
        async with self.sessions() as session, session.begin():
            await self._context(session)
            await self._validate_run(session, task)
            current = await self._lookup(session, task, attempt)
            if (
                current is None or current.reservation_id != grant.record.reservation_id
                or current.status != "RESERVED"
            ):
                raise N4LedgerError("attempt no longer owns an open reservation")
            reason = failure_reason
            if receipt is None:
                reason = "UNCERTAIN_HOLD"
            elif receipt.cost_usd > current.reserved_usd:
                reason = ESCROW_REVIEW_REQUIRED
            elif findings is not None and receipt.finish_reason != "stop":
                raise N4LedgerError("non-complete provider output cannot be committed")
            await account_call(
                session, authority=self.authority, reservation_id=current.reservation_id,
                billed_usd=receipt.cost_usd if receipt else None,
                input_tokens=receipt.input_tokens if receipt else (
                    observed_usage.input_tokens if observed_usage else None),
                output_tokens=receipt.output_tokens if receipt else (
                    observed_usage.output_tokens if observed_usage else None),
                provider_request_id=receipt.provider_request_id if receipt else (
                    observed_usage.provider_request_id if observed_usage else None),
                actual_model_name=receipt.model if receipt else (
                    observed_usage.model if observed_usage else None),
                actual_provider=receipt.provider if receipt else (
                    observed_usage.provider if observed_usage else None),
            )
            if reason is not None:
                await block_window(session, authority=self.authority, run_id=task.run_id,
                                   window_ordinal=0, reason=reason)
            else:
                assert findings is not None
                if (task.step == "n4-global-coverage") != (findings.coverage_snapshot is not None):
                    raise N4LedgerError("global checkpoint contract mismatch")
                await commit_window(
                    session, authority=self.authority, run_id=task.run_id, window_ordinal=0,
                    findings=list(findings.findings), unresolved_refs=findings.unresolved_refs,
                    incomplete_reason=findings.incomplete_reason,
                    **({"coverage_snapshot": findings.coverage_snapshot}
                       if findings.coverage_snapshot is not None else {}),
                )
            settled = await self._lookup(session, task, attempt)
            if settled is None:
                raise N4LedgerError("settled reservation missing")
            return settled

    async def finalize_global_coverage(
        self, task: ReviewTask, attempt: int, *, stop_reason: str | None,
    ) -> None:
        """Freeze the last settled checkpoint before the B1 candidate is built.

        A denied reservation must not be retried after the user has seen the
        partial result, even if budget later increases. No new charge or
        source/result mutation occurs. The authority lock serializes reserve.
        """
        if task.step != "n4-global-coverage":
            raise N4LedgerError("unexpected recovery task")
        async with self.sessions() as session, session.begin():
            await self._context(session)
            await self._validate_run(session, task)
            record = await self._lookup(session, task, attempt)
            if (
                record is None or record.status != "SETTLED" or record.findings is None
                or record.findings.coverage_snapshot is None
                or record.blocked_reason not in (
                    None, *GLOBAL_COVERAGE_REASONS, "REVIEW_OUTPUT_TRUNCATED", "INVALID_PROVIDER_ENVELOPE",
                )
            ):
                raise N4LedgerError("cannot finalize unsettled or superseded global coverage")
            snapshot = record.findings.coverage_snapshot
            if snapshot.get("finalized"):
                return
            digest = sha256(json.dumps(
                sorted(record.findings.findings, key=lambda item: str(item["finding_key"])),
                sort_keys=True, ensure_ascii=False, separators=(",", ":"),
            ).encode("utf-8")).hexdigest()
            refs = [*record.findings.unresolved_refs, {
                GLOBAL_COVERAGE_SNAPSHOT_KEY: {
                    **snapshot, "findings_sha256": digest, "finalized": True,
                    "recovery_stop": stop_reason,
                },
            }]
            changed = await session.scalar(text("""
                UPDATE public.n4_extraction_windows
                   SET unresolved_refs = CAST(:refs AS jsonb)
                 WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
                   AND ordinal = 0 AND findings_sha256 = :digest
                   AND status IN ('EXAMINED', 'BLOCKED')
                   AND NOT EXISTS (
                     SELECT 1 FROM public.n4_usage_reservations
                      WHERE tenant_id = CAST(:tenant AS uuid) AND run_id = CAST(:run AS uuid)
                        AND status IN ('RESERVED', 'UNKNOWN')
                   )
                 RETURNING ordinal
            """), {**self._params(task), "refs": json.dumps(refs), "digest": digest})
            if changed != 0:
                raise N4LedgerError("global coverage finalization lost its checkpoint")

    async def reconcile_unknown(
        self, task: ReviewTask, attempt: int, *, actual_provider: str, reason: str,
        confirmed_attempt_stopped: bool = False,
    ) -> SpendRecord:
        """Explicit operator reconciliation; never called as an automatic retry.

        A RESERVED orphan whose UNKNOWN cleanup failed may only be recovered
        after the operator independently confirms the invocation has stopped.
        """
        async with self.sessions() as session, session.begin():
            await self._context(session)
            await self._validate_run(session, task)
            record = await self._lookup(session, task, attempt)
            if record is None or record.status not in ("UNKNOWN", "RESERVED"):
                raise N4LedgerError("no UNKNOWN or orphaned reservation to reconcile")
            if record.status == "RESERVED":
                if confirmed_attempt_stopped is not True:
                    raise N4LedgerError("operator must verify the reserved attempt has stopped")
                status = await account_call(
                    session, authority=self.authority, reservation_id=record.reservation_id,
                    billed_usd=None,
                )
                if status != "UNKNOWN":
                    raise N4LedgerError("reservation changed during orphan reconciliation")
                await block_window(session, authority=self.authority, run_id=task.run_id,
                                   window_ordinal=0, reason="UNCERTAIN_HOLD")
            if record.observed_usage is not None and record.observed_usage.model is None:
                # The existing pessimistic helper fills a missing actual model
                # from the requested model. Never manufacture observed identity.
                raise N4LedgerError("provider model identity requires operator verification")
            unverified = record.observed_usage is None
            if unverified:
                if not reason or not reason.strip():
                    raise ValueError("a bounded operator reason is required")
                reason = f"{MODEL_UNVERIFIED}: {reason.strip()}"
            await settle_unknown_pessimistically(
                session, authority=self.authority, reservation_id=record.reservation_id,
                actual_provider=actual_provider, reason=reason,
            )
            if unverified:
                await block_window(session, authority=self.authority, run_id=task.run_id,
                                   window_ordinal=0, reason=MODEL_UNVERIFIED)
            settled = await self._lookup(session, task, attempt)
            if settled is None:
                raise N4LedgerError("reconciled reservation missing")
        if unverified:
            _log.warning("review_run_pessimistic_reconciliation", extra={
                "run_id": str(task.run_id), "idempotency_key": task.key(attempt),
                "model_identity_status": MODEL_UNVERIFIED, "settled_cost_usd": str(settled.spent_usd),
            })
        return settled

"""
Alert DTO Mappers.

Provides centralized mapping between domain entities and DTOs.
This separates transformation logic from use cases, following hexagonal architecture.
Refers to Suite ID: TS-BUG-ALRT-IMPORT-001.
"""

from uuid import UUID

from src.alerts.application.dtos import AlertResponse
from src.alerts.domain.models import Alert
from src.alerts.domain.severity_assessment import (
    SeverityStatus,
    SeverityValue,
    assess_finding_severity,
    read_severity_assessment,
)


class AlertMapper:
    """Maps Alert domain entities to AlertResponse DTOs."""

    @staticmethod
    def _detection_evidence(
        metadata: dict[str, object], source_clause_id: UUID | None
    ) -> dict[str, object] | None:
        """Return detector provenance without conflating reviewer evidence lists."""
        evidence = metadata.get("detection_evidence")
        if isinstance(evidence, dict):
            return evidence

        provenance = metadata.get("source_provenance")
        if not isinstance(provenance, dict) or provenance.get("verification_status") != "VERIFIED":
            provenance = None
        references = provenance.get("source_references") if provenance is not None else None
        if isinstance(references, list) and len(references) == 1 and source_clause_id is not None:
            reference = references[0]
            if isinstance(reference, dict):
                try:
                    document_id = str(UUID(str(reference.get("document_id"))))
                    revision_id = str(UUID(str(reference.get("revision_id"))))
                    clause_id = UUID(str(reference.get("clause_id")))
                except (TypeError, ValueError):
                    pass
                else:
                    locator = reference.get("clause_code")
                    if clause_id == source_clause_id and isinstance(locator, str) and locator.strip():
                        # This is a revision-bound navigation locator, never a
                        # quoted source statement.
                        return {
                            "source_clause_id": str(clause_id),
                            "source_document_id": document_id,
                            "source_revision_id": revision_id,
                            "source_locator": locator,
                        }

        # Compatibility with historical detector payloads. Reviewer evidence is
        # stored as a list, so only dict-shaped legacy values can be detector
        # provenance.
        legacy = metadata.get("evidence")
        if isinstance(legacy, dict):
            return legacy
        legacy_coherence = metadata.get("coherence_evidence")
        if isinstance(legacy_coherence, dict):
            return legacy_coherence
        return None

    @staticmethod
    def _evidence_status(metadata: dict[str, object]) -> str | None:
        """Explicit evidence status of a risk alert; None when no provenance was recorded."""
        provenance = metadata.get("source_provenance")
        if not isinstance(provenance, dict):
            return None
        # Historical provenance (no quote_verification_status) was produced without the
        # quote check, so its "VERIFIED" is unknown evidence: show neither label.
        quote_status = provenance.get("quote_verification_status")
        if quote_status not in ("VERIFIED", "NOT_VERIFIED"):
            return None
        verified = provenance.get("verification_status") == "VERIFIED" and quote_status == "VERIFIED"
        return "VERIFIED" if verified else "NOT_VERIFIED"

    @staticmethod
    def _finding_payload(alert: Alert, metadata: dict[str, object]) -> dict[str, object] | None:
        """The finding a RISK alert was generated from (AlertGenerator.generate_risk_alerts).

        Rule alerts persisted by the coherence repository also keep ``raw``, but
        always carry a ``rule_id``; only rule-less risk alerts are finding-derived.
        """
        if alert.rule_id or str(alert.alert_type or "").lower() != "risk":
            return None
        raw = metadata.get("raw")
        return raw if isinstance(raw, dict) else None

    @staticmethod
    def _severity_assessment(
        metadata: dict[str, object], finding: dict[str, object] | None
    ) -> tuple[SeverityStatus, SeverityValue | None]:
        if finding is None:
            return "ASSESSED", None
        persisted = read_severity_assessment(metadata.get("severity_assessment"))
        # Alerts created before the assessment was persisted: same rule, same finding.
        return persisted if persisted is not None else assess_finding_severity(finding)

    @staticmethod
    def _finding_source(
        metadata: dict[str, object], finding: dict[str, object] | None
    ) -> dict[str, object] | None:
        if finding is None:
            return None
        quote = finding.get("source_quote")
        page = finding.get("page_number")
        clause_ref = finding.get("clause_ref")
        document_id: str | None = None
        provenance = metadata.get("source_provenance")
        if isinstance(provenance, dict) and provenance.get("verification_status") == "VERIFIED":
            references = provenance.get("source_references")
            if isinstance(references, list) and len(references) == 1:
                reference = references[0]
                if isinstance(reference, dict):
                    try:
                        document_id = str(UUID(str(reference.get("document_id"))))
                    except (TypeError, ValueError):
                        document_id = None
        return {
            "review_document_id": document_id,
            "clause_ref": clause_ref.strip()
            if isinstance(clause_ref, str) and clause_ref.strip()
            else None,
            "quote": quote
            if finding.get("source_quote_status") == "VERIFIED"
            and isinstance(quote, str)
            and quote.strip()
            else None,
            "page_number": page
            if finding.get("page_verification_status") == "PAGE_LOCATED"
            and type(page) is int
            and page >= 1
            else None,
        }

    @staticmethod
    def to_response(alert: Alert, tenant_id: UUID) -> AlertResponse:
        """
        Convert domain Alert to AlertResponse DTO.

        Args:
            alert: Domain Alert entity
            tenant_id: Tenant identifier for response

        Returns:
            AlertResponse DTO
        """
        sla_policy_name, sla_due_at = alert.calculate_sla_due_at()
        metadata = Alert.normalize_metadata(alert.alert_metadata)
        finding = AlertMapper._finding_payload(alert, metadata)
        severity_status, severity_proposed = AlertMapper._severity_assessment(metadata, finding)
        from src.analysis.domain.selective_review import (
            CANDIDATE,
            acceptance_source,
            marker,
            published_coverage_fields,
        )

        selective = marker(metadata)
        public_fields = {}
        if selective is not None and selective.get("kind") == CANDIDATE:
            public_metadata: dict[str, object] = {key: metadata[key] for key in (
                "epc_control_id", "finding_type", "negotiation_ask", "document_id",
                "document_revision_id", "quotes", "coverage_notice", "description",
            ) if key in metadata}
            public_metadata["control_coverage"] = published_coverage_fields(metadata.get("control_coverage"))
            public_metadata["finding_hash"] = selective.get("finding_hash")
            public_metadata["hitl_review_row_id"] = metadata.get("hitl_review_row_id")
            public_fields = {
                "approval_status": str(alert.approval_status.value).upper(),
                "alert_metadata": public_metadata,
                "acceptance_source": acceptance_source(selective.get("decision")),
            }
        return AlertResponse.model_validate(
            {
                **public_fields,
                "id": alert.id,
                "project_id": alert.project_id,
                "tenant_id": tenant_id,
                "rule_code": alert.rule_id or "AI_EXTRACTED",
                "category": Alert.coerce_category(alert.category),
                "severity": alert.severity.value
                if hasattr(alert.severity, "value")
                else str(alert.severity),
                "severity_status": severity_status,
                "severity_proposed": severity_proposed,
                "finding_source": AlertMapper._finding_source(metadata, finding),
                "message": Alert.coerce_text(alert.title, alert.description, "Untitled alert"),
                "status": alert.status.value
                if hasattr(alert.status, "value")
                else str(alert.status),
                "affected_entities": Alert.normalize_affected_entities(alert.affected_entities),
                "source_clause_id": alert.source_clause_id,
                "detection_evidence": AlertMapper._detection_evidence(
                    metadata, alert.source_clause_id
                ),
                "evidence_status": AlertMapper._evidence_status(metadata),
                "economic_discrepancy_key": metadata.get("economic_discrepancy_key"),
                "coherence_facts": metadata.get("coherence_facts")
                if isinstance(metadata.get("coherence_facts"), dict) else None,
                "economic_impact_accounting": metadata.get("economic_impact_accounting"),
                "related_rule_codes": metadata.get("related_rule_codes", []),
                "severity_qualification": metadata.get("severity_qualification"),
                "original_row_binding": metadata.get("original_row_binding"),
                "reviewed_by": alert.reviewed_by,
                "reviewed_at": alert.reviewed_at,
                "root_cause": metadata.get("root_cause"),
                "sla_policy_name": sla_policy_name,
                "sla_due_at": sla_due_at,
                "created_at": Alert.coerce_datetime(alert.created_at),
            }
        )

    @staticmethod
    def to_response_list(alerts: list[Alert], tenant_id: UUID) -> list[AlertResponse]:
        """
        Convert a list of Alert entities to AlertResponse DTOs.

        Args:
            alerts: List of domain Alert entities
            tenant_id: Tenant identifier for response

        Returns:
            List of AlertResponse DTOs
        """
        return [AlertMapper.to_response(alert, tenant_id) for alert in alerts]

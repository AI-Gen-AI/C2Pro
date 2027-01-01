"""Legacy procurement prototypes no longer accept documentary inputs for egress."""

from unittest.mock import Mock

import pytest

from src.core.ai.document_egress_policy import EgressBlocked
from src.procurement.application.bom_builder_service import BOMBuilderService
from src.procurement.application.wbs_generator_service import WBSGenerationService


@pytest.mark.parametrize(
    ("service_type", "inputs"),
    [(WBSGenerationService, ("synthetic contract canary",)), (BOMBuilderService, ([], []))],
    ids=["wbs", "bom"],
)
def test_unscoped_procurement_prototype_never_reaches_provider(service_type, inputs):
    provider = Mock()
    service = service_type(provider)
    with pytest.raises(EgressBlocked):
        service.run(*inputs)
    assert provider.mock_calls == []

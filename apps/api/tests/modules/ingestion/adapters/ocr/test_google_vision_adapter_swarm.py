"""The external OCR adapter cannot send documents; local mock OCR still runs."""

from unittest.mock import Mock

import pytest

from src.core.ai.document_egress_policy import EgressBlocked
from src.modules.ingestion.adapters.ocr.google_vision_adapter import (
    GoogleVisionOCRAdapter,
    MockGoogleVisionOCRAdapter,
)


@pytest.mark.asyncio
async def test_external_google_vision_closed_before_any_sdk_call():
    adapter = GoogleVisionOCRAdapter(credentials_path="not-a-real-file")
    assert not hasattr(adapter, "client")
    transport = Mock()
    adapter.client = transport
    with pytest.raises(EgressBlocked):
        await adapter.process_pdf_page(b"synthetic document canary")
    assert transport.mock_calls == []


class TestMockGoogleVisionOCRAdapter:
    """Unit tests for MockGoogleVisionOCRAdapter (no external dependencies)."""

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_confidence_is_always_0_92(self):
        """process_pdf_page always returns confidence == 0.92."""
        adapter = MockGoogleVisionOCRAdapter()
        result = await adapter.process_pdf_page(b"some pdf content")
        assert result["confidence"] == pytest.approx(0.92)

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_provider_is_always_google_vision_ocr(self):
        """process_pdf_page always returns provider == 'GoogleVisionOCR'."""
        adapter = MockGoogleVisionOCRAdapter()
        result = await adapter.process_pdf_page(b"some pdf content")
        assert result["provider"] == "GoogleVisionOCR"

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_bboxes_always_has_4_items(self):
        """process_pdf_page always returns exactly 4 bounding boxes."""
        adapter = MockGoogleVisionOCRAdapter()
        result = await adapter.process_pdf_page(b"any content here")
        assert len(result["bboxes"]) == 4

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_same_input_produces_same_text(self):
        """Same page_content always yields identical text (deterministic MD5 hash)."""
        adapter = MockGoogleVisionOCRAdapter()
        content = b"deterministic input bytes"
        result_a = await adapter.process_pdf_page(content)
        result_b = await adapter.process_pdf_page(content)
        assert result_a["text"] == result_b["text"]

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_different_inputs_produce_different_text(self):
        """Different page_content values produce different hash substrings in text."""
        adapter = MockGoogleVisionOCRAdapter()
        result_a = await adapter.process_pdf_page(b"first document page")
        result_b = await adapter.process_pdf_page(b"second document page")
        assert result_a["text"] != result_b["text"]

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_text_contains_md5_hash_substring(self):
        """Result text contains an 8-char hex hash derived from the content MD5."""
        import hashlib

        adapter = MockGoogleVisionOCRAdapter()
        content = b"test content for hash check"
        result = await adapter.process_pdf_page(content)

        expected_hash = hashlib.md5(content).hexdigest()[:8]
        assert expected_hash in result["text"]

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_result_has_all_required_keys(self):
        """OCRResult contains all required keys: text, bboxes, confidence, provider."""
        adapter = MockGoogleVisionOCRAdapter()
        result = await adapter.process_pdf_page(b"content")
        assert set(result.keys()) >= {"text", "bboxes", "confidence", "provider"}

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_empty_bytes_still_returns_valid_result(self):
        """Empty bytes input still produces a valid OCRResult (no exception)."""
        adapter = MockGoogleVisionOCRAdapter()
        result = await adapter.process_pdf_page(b"")
        assert result["confidence"] == pytest.approx(0.92)
        assert len(result["bboxes"]) == 4

    @pytest.mark.asyncio
    @pytest.mark.red_phase
    async def test_same_input_different_adapter_instances_same_output(self):
        """Two separate MockGoogleVisionOCRAdapter instances produce identical output."""
        content = b"shared input content"
        adapter_a = MockGoogleVisionOCRAdapter()
        adapter_b = MockGoogleVisionOCRAdapter()
        result_a = await adapter_a.process_pdf_page(content)
        result_b = await adapter_b.process_pdf_page(content)
        assert result_a["text"] == result_b["text"]
        assert result_a["confidence"] == result_b["confidence"]

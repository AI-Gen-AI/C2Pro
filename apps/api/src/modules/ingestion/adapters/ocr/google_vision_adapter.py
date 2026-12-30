"""Google Vision transport is closed; local synthetic fixtures remain available."""

import structlog

from src.core.ai.document_egress_policy import EgressBlocked
from src.modules.ingestion.application.ports import OCRAdapter, OCRResult

logger = structlog.get_logger(__name__)


class GoogleVisionOCRAdapter(OCRAdapter):
    """Unsupported receiver: the old raw page call never checked project authorization."""

    def __init__(
        self,
        credentials_path: str | None = None,
        min_confidence: float = 0.0,
    ):
        # Do not initialize credentials or a remote transport.
        self.credentials_path = credentials_path
        self.min_confidence = min_confidence

    async def process_pdf_page(self, page_content: bytes) -> OCRResult:  # noqa: ARG002
        # A missing approved OCR receiver has no fallback to transmitting raw bytes.
        raise EgressBlocked()


class MockGoogleVisionOCRAdapter(OCRAdapter):
    """
    Mock Google Cloud Vision adapter for testing without API credentials.

    This adapter simulates Google Vision API responses without making
    actual API calls. Useful for:
    - Testing fallback logic without API costs
    - Development without Google Cloud credentials
    - Integration tests without external dependencies

    Returns synthetic results with high confidence scores to simulate
    premium OCR quality.
    """

    def __init__(self, min_confidence: float = 0.0):
        """Initialize mock Google Vision adapter."""
        self.min_confidence = min_confidence

        logger.info(
            "mock_google_vision_adapter_initialized",
            min_confidence=min_confidence,
        )

    async def process_pdf_page(self, page_content: bytes) -> OCRResult:
        """
        Process a PDF page with mock Google Vision OCR.

        Returns synthetic high-quality OCR results to simulate
        Google Vision's premium OCR performance.

        Args:
            page_content: Binary content of the PDF page

        Returns:
            OCRResult with synthetic high-confidence results
        """
        import hashlib

        # Generate deterministic text
        content_hash = hashlib.md5(page_content).hexdigest()[:8]
        text = f"Google Vision mock OCR: High-quality extraction (hash: {content_hash})"

        # Generate high-confidence bounding boxes
        bboxes = [
            [0.1, 0.1, 0.9, 0.15, 0.98],   # Header
            [0.1, 0.2, 0.45, 0.5, 0.97],   # Left column
            [0.5, 0.2, 0.9, 0.5, 0.96],    # Right column
            [0.1, 0.55, 0.9, 0.85, 0.95],  # Body
        ]

        # High overall confidence (simulating premium OCR)
        confidence = 0.92

        result: OCRResult = {
            "text": text,
            "bboxes": bboxes,
            "confidence": confidence,
            "provider": "GoogleVisionOCR",
        }

        logger.debug(
            "mock_google_vision_processed",
            page_size_bytes=len(page_content),
            confidence=confidence,
        )

        return result

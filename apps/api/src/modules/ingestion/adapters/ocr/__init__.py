"""
OCR Adapter Implementations for C2Pro Ingestion.

This package contains concrete implementations of the OCRAdapter interface
for various OCR providers.

Available Adapters:
- MockOCRAdapter: Simple mock for testing
- ConfigurableMockOCRAdapter: Mock with configurable confidence
- TesseractOCRAdapter: Tesseract OCR integration (primary provider)
- GoogleVisionOCRAdapter: external transport closed; fails before processing
- MockGoogleVisionOCRAdapter: Mock Google Vision for testing
"""

from .google_vision_adapter import GoogleVisionOCRAdapter, MockGoogleVisionOCRAdapter
from .mock_ocr_adapter import ConfigurableMockOCRAdapter, MockOCRAdapter
from .tesseract_adapter import TesseractOCRAdapter

__all__ = [
    "MockOCRAdapter",
    "ConfigurableMockOCRAdapter",
    "TesseractOCRAdapter",
    "GoogleVisionOCRAdapter",
    "MockGoogleVisionOCRAdapter",
]

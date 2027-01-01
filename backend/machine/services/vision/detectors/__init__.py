"""The print-failure detectors to choose from (UI setting
``smart.spaghetti_detector``). How to add one:
``.agent/component/failure_detector.md``."""
from __future__ import annotations

from services.vision.detectors.base import DetectorError, FailureDetector
from services.vision.detectors.printguard_light import PrintGuardLight

DETECTORS: dict[str, type[FailureDetector]] = {
    PrintGuardLight.id: PrintGuardLight,
}
DEFAULT_DETECTOR = PrintGuardLight.id

__all__ = ["DEFAULT_DETECTOR", "DETECTORS", "DetectorError", "FailureDetector"]

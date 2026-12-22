"""What a print-failure detector is. To exchange or add one, read
``.agent/component/failure_detector.md``.

A detector looks at one camera picture and says how sure it is that the
print has failed (spaghetti). Everything else — when to look, how many bad
pictures in a row, warning or pausing — is ``SpaghettiService`` and the
same for every detector.

It runs in a process of its own (``detector_worker``): what it loads,
crashes with or leaks never reaches the machine backend.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar


class DetectorError(RuntimeError):
    """Cannot install, load or look; the text is shown to the operator."""


class FailureDetector(ABC):
    #: The value of the UI setting ``smart.spaghetti_detector``, and its folder's name.
    id: ClassVar[str]
    name: ClassVar[str]
    #: Shown to the operator: the licence and where it comes from.
    license: ClassVar[str]
    source: ClassVar[str]
    #: The score from which a picture counts as failed, per UI sensitivity.
    #: Scores of different detectors do not compare, so each brings its own.
    thresholds: ClassVar[dict[str, float]]

    def __init__(self, folder: Path) -> None:
        """``folder``: this detector's own (``data/detectors/<id>``); it may not exist yet."""
        self.folder = folder

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @abstractmethod
    def installed(self) -> bool:
        """Everything it needs is there. Quick; asked in the machine backend."""

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @abstractmethod
    def install(self) -> None:
        """Fetch what it needs (blocking, may take minutes). Raises :class:`DetectorError`."""

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @abstractmethod
    def load(self) -> None:
        """Get ready to look; once per process. Raises :class:`DetectorError`."""

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    @abstractmethod
    def score(self, jpeg: bytes) -> float:
        """0 (fine) ... 1 (failed) for one camera picture. Raises :class:`DetectorError`."""


__all__ = ["DetectorError", "FailureDetector"]

"""Runs one print-failure detector in a process of its own.

``python -m services.vision.detector_worker <detector id> <folder>``, started
by ``SpaghettiService`` for a print and ended after it: the model's memory is
used only then, LinuxCNC and the UI come first (``nice``), and a crash (an
instruction the CPU does not know, out of memory) ends only this process.

stdin: per picture its length (4 bytes, little endian) and the JPEG.
stdout: one JSON object per line, ``{"ready": true}`` once loaded, then
``{"score": 0.12}`` per picture; ``{"error": "..."}`` instead of either.
``--install`` as a third argument: fetch what the detector needs, then exit.
"""
from __future__ import annotations

import json
import os
import struct
import sys
from pathlib import Path
from typing import IO, Any

_NICENESS = 15
#: Darker than this (mean, 0 ... 255) shows nothing to judge.
_DARK = 14


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def _background() -> None:
    try:
        os.nice(_NICENESS)
    except OSError:
        pass
    try:
        Path("/proc/self/oom_score_adj").write_text("800", encoding="ascii")
    except OSError:
        pass


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def too_dark(jpeg: bytes) -> bool:
    import io

    from PIL import Image, ImageStat

    with Image.open(io.BytesIO(jpeg)) as image:
        image.draft("L", (64, 64))
        return ImageStat.Stat(image.convert("L")).mean[0] < _DARK


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def serve(detector: Any, source: IO[bytes], say: Any) -> None:
    """Answer every picture until stdin closes."""
    while len(head := source.read(4)) == 4:
        jpeg = source.read(struct.unpack("<I", head)[0])
        try:
            if too_dark(jpeg):
                say({"error": "the picture is too dark"})
            else:
                say({"score": round(min(1.0, max(0.0, detector.score(jpeg))), 4)})
        except Exception as exc:  # noqa: BLE001 - the next picture may be fine
            say({"error": str(exc) or type(exc).__name__})


# @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
def main(argv: list[str]) -> int:
    from services.vision.detectors import DETECTORS

    _background()
    # stdout carries the answers; whatever a library prints goes to stderr
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    def say(answer: dict[str, Any]) -> None:
        out.write(json.dumps(answer) + "\n")
        out.flush()

    try:
        detector = DETECTORS[argv[0]](Path(argv[1]))
        if "--install" in argv[2:]:
            detector.install()
            say({"ready": True})
            return 0
        detector.load()
    except Exception as exc:  # noqa: BLE001 - told to the operator
        say({"error": str(exc) or type(exc).__name__})
        return 1
    say({"ready": True})
    serve(detector, sys.stdin.buffer, say)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

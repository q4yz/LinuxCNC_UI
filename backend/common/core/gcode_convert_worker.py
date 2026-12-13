"""Converts one slicer upload in a process of its own.

``ProgramFileService`` runs ``python -m core.gcode_convert_worker`` for
a background conversion. On a CB1 a big print takes minutes of CPU and
hundreds of MB: in the system service that starved every other request
(the UI showed "waiting for the machine backend…") and the memory stayed
with the service. Here it runs at a lower priority, the memory goes back
to the system when the process exits, and an out-of-memory kill takes
only this process (it inherits the UI's raised OOM score).

Protocol: stdin is a pickled job from the parent (the same code base,
never outside input): ``text``, ``args``, ``kwargs`` for
:func:`core.gcode_converter.convert` and ``part``, the file the program
is written to. stdout is a JSON object ``{"notes": [...]}``.
"""
from __future__ import annotations

import json
import os
import pickle
import sys
from pathlib import Path
from typing import Any, Dict

#: Notes sent back to the parent (it logs them).
MAX_NOTES = 50
#: ``nice`` increment: LinuxCNC and the UI come first.
NICENESS = 10


# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def run(job: Dict[str, Any]) -> Dict[str, Any]:
    """Convert ``job`` and write the program to ``job["part"]``."""
    from core.gcode_converter import convert, convert_file

    if "source" in job:
        notes, count = convert_file(
            Path(job["source"]), Path(job["part"]), *job["args"], **job["kwargs"], max_notes=MAX_NOTES
        )
        return {"notes": notes, "count": count}
    result = convert(job["text"], *job["args"], **job["kwargs"])
    Path(job["part"]).write_bytes(result.text.encode("utf-8"))
    return {"notes": [str(note) for note in result.notes[:MAX_NOTES]], "count": len(result.notes)}


# @intent:INT-0044 Every file root goes through one FileService with per-root policy
def main() -> int:
    try:
        os.nice(NICENESS)
    except OSError:
        pass
    job = pickle.load(sys.stdin.buffer)
    json.dump(run(job), sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())

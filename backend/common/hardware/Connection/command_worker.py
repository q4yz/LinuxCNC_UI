"""The process that owns one ``linuxcnc.command()`` channel.

LinuxCNC's Python module holds the GIL while it sends (up to 5 s when
``milltask`` hangs) and in ``wait_complete()``. Here that stops only this
process; the backend waits on a pipe, which releases its GIL
(``command_process.py``). Run as a plain script: it imports nothing of the
backend. It ends when its stdin closes, i.e. with the backend.

One JSON line per request, one per reply::

    {"call": "jog", "args": [0, 0, 1]}  -> {"serial": 7, "acked": true}
    {"wait": 1.0}                       -> {"result": 1, "serial": 7}
                                        -> {"error": "..."}
"""
from __future__ import annotations

import json
import os
import signal
import sys
import time


# @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
def main() -> None:
    # This folder has modules named like common ones (core, errors).
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]
    # LinuxCNC's C++ code prints to stdout: keep the pipe for the replies.
    replies = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def reply(**message: object) -> None:
        replies.write(json.dumps(message) + "\n")

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def wait_complete(timeout: float) -> int:
        """The module's own one says "done" as soon as another lane's
        command arrives. -1: not finished in time."""
        deadline = time.monotonic() + timeout
        while True:
            stat.poll()
            if int(stat.echo_serial_number) >= int(command.serial) and stat.state != linuxcnc.RCS_EXEC:
                return int(stat.state)
            if time.monotonic() >= deadline:
                return -1
            time.sleep(0.01)

    try:
        import linuxcnc

        command = linuxcnc.command()
        stat = linuxcnc.stat()
    except Exception as exc:  # noqa: BLE001 - LinuxCNC is not running
        reply(error=str(exc) or type(exc).__name__)
        return
    reply(methods=[name for name in dir(command) if not name.startswith("_")])

    for line in sys.stdin:
        try:
            request = json.loads(line)
            if "wait" in request:
                reply(result=wait_complete(float(request["wait"])), serial=int(command.serial))
                continue
            getattr(command, request["call"])(*request["args"])
            serial = int(command.serial)
            # The module does not say when milltask never took the command.
            stat.poll()
            reply(serial=serial, acked=int(stat.echo_serial_number) - serial >= 0)
        except Exception as exc:  # noqa: BLE001 - the reason goes to the backend
            reply(error=str(exc) or type(exc).__name__)


if __name__ == "__main__":
    main()

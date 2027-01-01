"""The process that owns one ``linuxcnc.command()`` channel."""
from __future__ import annotations

import json
import os
import signal
import sys
import time


# @intent:INT-0145 The process that owns one linuxcnc.command() channel
def main() -> None:
    # This folder has modules named like common ones (core, errors).
    sys.path[:] = [p for p in sys.path if os.path.abspath(p or ".") != os.path.dirname(os.path.abspath(__file__))]
    # LinuxCNC's C++ code prints to stdout: keep the pipe for the replies.
    replies = os.fdopen(os.dup(1), "w", buffering=1, encoding="utf-8")
    os.dup2(2, 1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)

    # @intent:INT-0145 The process that owns one linuxcnc.command() channel
    def reply(**message: object) -> None:
        replies.write(json.dumps(message) + "\n")

    # @intent:INT-0145 The process that owns one linuxcnc.command() channel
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

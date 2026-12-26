"""``linuxcnc.command()`` in its own process (``command_worker.py``).

Has the methods of the real object, so ``channel_cmd`` uses either. A call
that LinuxCNC does not take raises instead of returning as if it had.
"""
from __future__ import annotations

import json
import select
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable, Optional, Sequence

from core.NonRepeatingLogger import NonRepeatingLogger

from .errors import CommandError, CommandTimeoutError, LinuxCNCUnavailableError

logger = NonRepeatingLogger("backend.hardware.connection.command_process")

WORKER = Path(__file__).with_name("command_worker.py")
#: Python and the linuxcnc module, on a slow board.
START_TIMEOUT_S = 20.0
#: LinuxCNC's module gives up on an answer after 5 s.
CALL_TIMEOUT_S = 8.0
NO_ANSWER = "LinuxCNC does not take commands (milltask does not answer)."


class CommandProcess:
    """One lane to LinuxCNC. Raises :class:`LinuxCNCUnavailableError` when
    LinuxCNC is not there (``_LazyChannel`` then tries again later)."""

    def __init__(self, argv: Optional[Sequence[str]] = None) -> None:
        self._argv = list(argv or [sys.executable, str(WORKER)])
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._rest = b""
        self._methods: frozenset[str] = frozenset()
        #: Serial number of the last command, as ``linuxcnc.command().serial``.
        self.serial: Optional[int] = None
        with self._lock:
            self._start()

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def _start(self) -> None:
        self._rest = b""
        self._proc = subprocess.Popen(self._argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        try:
            methods = self._read(START_TIMEOUT_S)["methods"]
            self._methods = frozenset(methods) if isinstance(methods, list) else frozenset()
        except CommandError as exc:
            self._kill()
            raise LinuxCNCUnavailableError(f"LinuxCNC's command channel: {exc}") from exc

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        proc.kill()
        proc.wait()
        for pipe in (proc.stdin, proc.stdout):
            if pipe is not None:
                pipe.close()

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def _read(self, timeout: float) -> dict[str, object]:
        """The next reply. The GIL is free meanwhile."""
        assert self._proc is not None and self._proc.stdout is not None
        deadline = time.monotonic() + timeout
        while b"\n" not in self._rest:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self._proc.stdout], [], [], left)[0]:
                raise CommandTimeoutError(NO_ANSWER)
            data = self._proc.stdout.read(4096)
            if not data:
                raise CommandError("the command process ended")
            self._rest += data
        line, self._rest = self._rest.split(b"\n", 1)
        reply: dict[str, object] = json.loads(line)
        if "error" in reply:
            raise CommandError(str(reply["error"]))
        return reply

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def _request(self, timeout: float, **request: object) -> dict[str, object]:
        with self._lock:
            if self._proc is None or self._proc.poll() is not None:
                self._kill()
                self._start()
            assert self._proc is not None and self._proc.stdin is not None
            try:
                self._proc.stdin.write(json.dumps(request).encode() + b"\n")
                reply = self._read(timeout)
            except (CommandTimeoutError, OSError) as exc:
                # Its late reply would answer the next request.
                logger.error("Command process restarted: %s", exc)
                self._kill()
                raise CommandTimeoutError(NO_ANSWER) from exc
            serial = reply.get("serial")
            self.serial = serial if isinstance(serial, int) else None
            return reply

    # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
    def wait_complete(self, timeout: float) -> int:
        result = self._request(timeout + CALL_TIMEOUT_S, wait=timeout)["result"]
        return result if isinstance(result, int) else -1

    def __getattr__(self, name: str) -> Callable[..., None]:
        if name.startswith("_") or name not in self._methods:
            raise AttributeError(name)

        # @intent:INT-0014 One shared command channel; one lock over each whole dispatch round-trip
        def call(*args: object) -> None:
            if not self._request(CALL_TIMEOUT_S, call=name, args=args).get("acked"):
                raise CommandTimeoutError(NO_ANSWER)

        return call


__all__ = ["CommandProcess", "CALL_TIMEOUT_S", "NO_ANSWER"]

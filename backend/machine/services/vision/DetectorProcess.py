"""The machine backend's end of ``detector_worker``: one child process that
scores pictures."""
from __future__ import annotations

import asyncio
import json
import os
import struct
import sys
from pathlib import Path

from services.vision.detectors import DetectorError

LOAD_TIMEOUT_S = 90.0
LOOK_TIMEOUT_S = 45.0
INSTALL_TIMEOUT_S = 1800.0


class DetectorProcess:
    def __init__(self, detector_id: str, folder: Path) -> None:
        self.detector_id = detector_id
        self._folder = folder
        self._process: asyncio.subprocess.Process | None = None

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _spawn(self, *extra: str) -> None:
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
        self._process = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "services.vision.detector_worker", self.detector_id, str(self._folder), *extra,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL, env=env)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def _answer(self, timeout: float) -> dict[str, object]:
        process = self._process
        assert process is not None and process.stdout is not None
        try:
            line = await asyncio.wait_for(process.stdout.readline(), timeout)
        except asyncio.TimeoutError as exc:
            await self.stop()
            raise DetectorError(f"the detector did not answer within {timeout:.0f} s") from exc
        except asyncio.CancelledError:
            await self.stop()  # a late answer must not be taken for the next picture's
            raise
        if not line:
            code = await process.wait()
            self._process = None
            why = f"signal {-code}: out of memory, or not made for this CPU" if code < 0 else f"exit code {code}"
            raise DetectorError(f"the detector's process ended ({why})")
        answer = json.loads(line)
        if "error" in answer:
            raise DetectorError(str(answer["error"]))
        return dict(answer)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def install(self) -> None:
        await self._spawn("--install")
        try:
            await self._answer(INSTALL_TIMEOUT_S)
        finally:
            await self.stop()

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def look(self, jpeg: bytes) -> float:
        """The picture's score; starts the process when it does not run."""
        if self._process is None or self._process.returncode is not None:
            await self._spawn()
            try:
                await self._answer(LOAD_TIMEOUT_S)
            except DetectorError:
                await self.stop()
                raise
        process = self._process
        assert process is not None and process.stdin is not None
        try:
            process.stdin.write(struct.pack("<I", len(jpeg)) + jpeg)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pass  # it died: _answer says why
        score = (await self._answer(LOOK_TIMEOUT_S))["score"]
        assert isinstance(score, (int, float))
        return float(score)

    # @intent:INT-0111 Spaghetti detection: an exchangeable detector in its own process looks at the print, off by default
    async def stop(self) -> None:
        process, self._process = self._process, None
        if process is None:
            return
        if process.returncode is None:
            try:
                process.kill()
            except ProcessLookupError:
                pass
        await process.wait()


__all__ = ["DetectorProcess"]

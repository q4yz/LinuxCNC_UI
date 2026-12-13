"""G-code sent by a slicer over the network (``routers/octoprint.py``).

Stores the file under ``nc_files/`` like the UI's own upload and, when
the slicer asks for it (OctoPrint's ``select`` / ``print``), loads it
into LinuxCNC through the machine backend.

``print`` (the slicer's "Upload and print") also **starts** it — only
when the operator switched that on (UI setting ``slicer.allow_start``,
Settings -> Slicer; off by default: a network upload then never sets the
machine in motion). The start is the Start button's: the machine
backend's ``program/run``, so the file's G28 / G29 run first and an
unhomed, switched-off or busy machine refuses.

With ``slicer.power_cycle`` on as well (Settings -> Slicer) the start is
``program/run_powered``: the E-stop is released and the machine switched
on for the job, and switched off once the job ended.

The calls to the machine backend carry the slicer's API key (a login's
token): the machine backend checks the caller like any other.

A slicer's ``.gcode`` is converted to ``.ngc`` in the background
(``ProgramFileService.save_upload(background=True)``, as the UI's own
upload): a long print takes minutes on a small host, longer than nginx
(and the slicer) wait for an answer. The upload answers at once; the
load / start the slicer asked for runs on a thread once the file is
converted (:meth:`SlicerUploadService.after_upload`), and not at all when
the conversion fails.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from functools import lru_cache
from typing import Any, BinaryIO, Optional

from domain_file_services import ProgramFileService, get_program_service
from services.MachineLifecycleService import linuxcnc_pids

logger = logging.getLogger("backend.system.slicer_upload")

#: The machine backend (runs with the LinuxCNC session) and its load route.
MACHINE_BACKEND = "http://127.0.0.1:8000"
LOAD_ROUTE = "/api/v1/modules/program/load"
RUN_ROUTE = "/api/v1/modules/program/run"
RUN_POWERED_ROUTE = "/api/v1/modules/program/run_powered"
LOAD_TIMEOUT_S = 10
#: UI setting (Settings -> Slicer): the slicer's "print" starts the file.
ALLOW_START_KEY = "slicer.allow_start"
#: UI setting: the slicer's start releases the E-stop and powers on, off when done.
POWER_CYCLE_KEY = "slicer.power_cycle"
#: How long a requested load / start waits for the background conversion (s).
CONVERSION_WAIT_S = 3600.0
CONVERSION_POLL_S = 0.5


class UnsupportedFileError(ValueError):
    """Not a G-code file LinuxCNC runs (``ProgramFileService.ALLOWED_EXTENSIONS``)."""


class SlicerUploadService:
    def __init__(self, programs: ProgramFileService, machine_backend: str = MACHINE_BACKEND) -> None:
        self._programs = programs
        self._machine_backend = machine_backend
        #: Load / start threads waiting for a conversion (:meth:`join_pending`).
        self._pending: list[threading.Thread] = []
        self._pending_lock = threading.Lock()

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def machine_running(self) -> bool:
        return bool(linuxcnc_pids())

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def save_stream(self, filename: str, directory: str, stream: BinaryIO) -> str:
        """Stream ``stream`` to ``directory/filename`` (overwriting, as
        OctoPrint does) and return that path relative to ``nc_files/``."""
        name = self._programs.safe_join(filename or "").name
        if not name:
            raise ValueError("empty filename")
        if not ProgramFileService.gcode_filter(name):
            allowed = ", ".join(ProgramFileService.ALLOWED_EXTENSIONS)
            raise UnsupportedFileError(f"{name}: only {allowed} files can be sent")
        path = "/".join(p for p in (directory.strip("/"), name) if p)
        self._programs.safe_join(path)
        path, size = self._programs.save_upload_stream(path, stream, background=True)
        logger.info("Slicer upload stored: %s (%d bytes)%s", path, size,
                    ", converting" if self.converting(path) else "")
        return path

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def save(self, filename: str, directory: str, data: bytes) -> str:
        """Store ``data`` as ``directory/filename`` (overwriting, as
        OctoPrint does) and return that path relative to ``nc_files/``.
        Only the file's own name counts; ``safe_join`` rejects ``..``.

        A ``.gcode`` is converted in the background: the returned ``.ngc``
        is listed as ``converting`` until it is written. ``FileExistsError``
        while the same file is still converting from an earlier upload."""
        import io

        return self.save_stream(filename, directory, io.BytesIO(data))

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    @staticmethod
    def converting(path: str) -> bool:
        """``path`` is still being converted (not failed, not done)."""
        state = ProgramFileService.conversion_state(path)
        return state is not None and state.get("error") is None

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def wait_converted(self, path: str, timeout: float = CONVERSION_WAIT_S) -> bool:
        """Wait until ``path``'s background conversion is done: ``True``
        when the file is there, ``False`` when it failed or took too long."""
        deadline = time.monotonic() + timeout
        while self.converting(path):
            if time.monotonic() >= deadline:
                logger.warning("Slicer upload %s still converting after %.0f s", path, timeout)
                return False
            time.sleep(CONVERSION_POLL_S)
        state = ProgramFileService.conversion_state(path)
        if state is not None:
            logger.warning("Slicer upload %s not loaded: conversion failed (%s)", path, state.get("error"))
            return False
        return self._programs.safe_join(path).is_file()

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def finish(self, path: str, select: bool, print_: bool, token: str = "") -> tuple[bool, bool]:
        """What the slicer asked for once the file is stored: ``print``
        starts it when allowed (else loads it like ``select``); ``(loaded,
        started)``."""
        if print_ and self.start_allowed():
            return self.start(path, token)
        if select or print_:
            return self.load(path, token), False
        return False, False

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def after_upload(self, path: str, select: bool, print_: bool, token: str = "") -> tuple[bool, bool]:
        """Run :meth:`finish` now, or, while ``path`` converts, on a thread
        once it is converted. Returns ``(loaded, started)`` — for a deferred
        one what will be tried: LinuxCNC runs (and, for a start, the
        operator allows it); the outcome is in the log."""
        if not (select or print_):
            return False, False
        if not self.converting(path):
            return self.finish(path, select, print_, token)

        # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
        def follow_up() -> None:
            if self.wait_converted(path):
                loaded, started = self.finish(path, select, print_, token)
                logger.info("Slicer upload %s converted: loaded=%s started=%s", path, loaded, started)

        thread = threading.Thread(target=follow_up, name=f"slicer upload {path}", daemon=True)
        with self._pending_lock:
            self._pending = [t for t in self._pending if t.is_alive()] + [thread]
        thread.start()
        running = self.machine_running()
        return running, running and print_ and self.start_allowed()

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def join_pending(self, timeout: Optional[float] = None) -> None:
        """Wait for the deferred loads / starts (tests, shutdown)."""
        with self._pending_lock:
            pending = list(self._pending)
        for thread in pending:
            thread.join(timeout)

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def load(self, path: str, token: str = "") -> bool:
        """Load ``path`` into LinuxCNC; ``False`` when LinuxCNC is not
        running or the machine backend refuses (e.g. a program runs)."""
        if not self.machine_running():
            logger.info("Slicer asked to load %s, but LinuxCNC is not running", path)
            return False
        if self._post(LOAD_ROUTE, {"filename": path}, f"load slicer upload {path}", token):
            logger.info("Slicer upload loaded into LinuxCNC: %s", path)
            return True
        return False

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    @staticmethod
    def _setting_on(key: str) -> bool:
        from exceptions import NotFoundError
        from services.UiSettingsService import get_ui_settings_service

        try:
            return get_ui_settings_service().read(key) is True
        except (NotFoundError, LookupError):
            return False
        except Exception as exc:  # noqa: BLE001 - fail closed on unexpected settings error
            logger.warning("Failed to read %s (%s); treating as disabled", key, exc)
            return False

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def start_allowed(self) -> bool:
        """The operator let the slicer start prints (``slicer.allow_start``)."""
        return self._setting_on(ALLOW_START_KEY)

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def power_cycle(self) -> bool:
        """The slicer's start powers the machine on and off (``slicer.power_cycle``)."""
        return self._setting_on(POWER_CYCLE_KEY)

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def start(self, path: str, token: str = "") -> tuple[bool, bool]:
        """Load ``path`` and start it like the Start button; ``(loaded,
        started)``. The machine backend refuses a start it cannot do
        (machine off, not homed, a program or routine running)."""
        if not self.load(path, token):
            return False, False
        route = RUN_POWERED_ROUTE if self.power_cycle() else RUN_ROUTE
        if self._post(route, None, f"start slicer upload {path}", token):
            logger.info("Slicer upload started: %s", path)
            return True, True
        return True, False

    # @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
    def _post(self, route: str, body: Optional[dict[str, Any]], what: str, token: str = "") -> bool:
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(
            self._machine_backend + route,
            data=json.dumps(body).encode("utf-8") if body is not None else b"",
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=LOAD_TIMEOUT_S):
                return True
        except OSError as exc:  # URLError / HTTPError (409 while a program runs, ...)
            logger.warning("Could not %s: %s", what, exc)
            return False


# @intent:INT-0049 Slicers upload through an OctoPrint-compatible subset served by the system backend
@lru_cache(maxsize=1)
def get_slicer_upload_service() -> SlicerUploadService:
    return SlicerUploadService(get_program_service())


__all__ = ["SlicerUploadService", "UnsupportedFileError", "get_slicer_upload_service"]

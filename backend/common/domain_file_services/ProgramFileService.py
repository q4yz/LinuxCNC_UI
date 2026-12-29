import json
import logging
import os
import pickle
import shutil
import subprocess
import sys
import threading
import time
from typing import Any, BinaryIO, Dict, Iterable, List, Optional
from pathlib import Path

from core.gcode_converter import convert, needs_conversion, ngc_name
from models.machineconfig.HardwareRecords import HardwareRecords

from .FileService import FileService, FileMetadata
from . import paths
from .MCodeFileService import MCodeFileService

logger = logging.getLogger("backend.domain_file_services.programs")

#: Uploads converting in the background: the stored path -> state
#: (``started``, ``error``). Shared by every service instance (one per request).
_CONVERSIONS: Dict[str, Dict[str, Any]] = {}
_CONVERSIONS_LOCK = threading.Lock()
#: How long a failed conversion stays in the listing (s).
FAILED_SHOWN_S = 600.0
#: One conversion at a time, whoever uploads: two big prints converting
#: at once ran a 1 GB board out of memory. The others wait (``converting``).
_CONVERSION_SLOT = threading.Semaphore(1)
#: Background conversions run in a converter process of their own
#: (tests that patch ``convert`` in this process switch it off).
CONVERT_IN_WORKER = True
#: Longest a converter process may run (s).
WORKER_TIMEOUT_S = 1800.0
#: Chunk size used when streaming uploads to disk (bytes).
_UPLOAD_CHUNK_BYTES = 64 * 1024


class ProgramFileService(FileService):
    """Manages G-code files in ``nc_files/``."""

    default_read_only = False
    #: ``.gcode`` / ``.gco`` / ``.g`` are converted to ``.ngc`` on upload.
    ALLOWED_EXTENSIONS = (".gcode", ".gco", ".g", ".ngc")

    # @intent:INT-0132 Manages G-code files in nc_files/
    @classmethod
    def gcode_filter(cls, name: str) -> bool:
        return name.lower().endswith(cls.ALLOWED_EXTENSIONS)

    def __init__(self, root: Optional[Path] = None) -> None:
        super().__init__(root or paths.NC_FILES_DIR)
        self.filename_filter = self.gcode_filter

    # @intent:INT-0132 Manages G-code files in nc_files/
    def read_head(self, filename: str, max_bytes: int = 524_288) -> bytes:
        """Read at most ``max_bytes`` raw bytes from the file's start.

        Slicer-embedded thumbnails (the ``; thumbnail begin/end``
        base64 comment blocks Cura / PrusaSlicer / Orca write) always
        live at the top of a program file, so the thumbnail endpoint
        can avoid loading multi-megabyte programs just to render a
        list icon.
        """
        path = self.resolve_program_path(filename)
        with path.open("rb") as fp:
            return fp.read(max_bytes)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def _refuse_m_code_name(self, path: str) -> None:
        """LinuxCNC looks for a subroutine in ``nc_files/`` first: a program
        named like an M-code's file would run instead of it."""
        name = ngc_name(path)
        if any(entry.name == name for entry in MCodeFileService().list_files()):
            raise ValueError(f"{name} is the name of an M-code: LinuxCNC would run this program instead of it. "
                             "Use another name or put it in a folder.")

    # @intent:INT-0132 Manages G-code files in nc_files/
    def save_upload_stream(self, filename: str, stream: BinaryIO, macro_names: Optional[Iterable[str]] = None,
                           background: bool = False) -> tuple[str, int]:
        """Stream an uploaded file straight to disk without buffering the whole
        program in memory. Returns ``(stored path, uploaded byte count)``."""
        self._refuse_m_code_name(filename)
        if not needs_conversion(filename):
            target = self.safe_join(filename)
            if target.exists() and self._is_path_read_only(target):
                raise PermissionError(f"Refusing to overwrite read-only file: {filename}")
            target.parent.mkdir(parents=True, exist_ok=True)
            part = target.with_name(f".{target.name}.part")
            written = 0
            try:
                with part.open("wb") as dst:
                    while chunk := stream.read(_UPLOAD_CHUNK_BYTES):
                        dst.write(chunk)
                        written += len(chunk)
                part.replace(target)
            finally:
                part.unlink(missing_ok=True)
            return filename, written

        stored = ngc_name(filename)
        target = self.safe_join(stored)
        if target.exists() and self._is_path_read_only(target):
            raise PermissionError(f"Refusing to overwrite read-only file: {stored}")
        if background:
            with _CONVERSIONS_LOCK:
                if (_CONVERSIONS.get(stored) or {}).get("error") is None and stored in _CONVERSIONS:
                    raise FileExistsError(f"{stored} is still being converted")
                _CONVERSIONS[stored] = {"started": time.time(), "error": None}
        target.parent.mkdir(parents=True, exist_ok=True)
        src_path = target.with_name(f".{target.name}.src")
        written = 0
        try:
            with src_path.open("wb") as dst:
                while chunk := stream.read(_UPLOAD_CHUNK_BYTES):
                    dst.write(chunk)
                    written += len(chunk)
        except Exception:
            src_path.unlink(missing_ok=True)
            if background:
                with _CONVERSIONS_LOCK:
                    _CONVERSIONS.pop(stored, None)
            raise
        if background:
            threading.Thread(
                target=self._convert_in_background,
                args=(filename, src_path, macro_names),
                name=f"convert {stored}",
                daemon=True,
            ).start()
            return stored, written
        try:
            return self._convert_and_store(filename, src_path, macro_names, in_worker=False), written
        finally:
            src_path.unlink(missing_ok=True)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def save_upload(self, filename: str, data: bytes, macro_names: Optional[Iterable[str]] = None,
                    background: bool = False) -> str:
        """Store an upload; returns the path it was (or will be) stored under.

        A slicer's ``.gcode`` is converted to LinuxCNC NGC and stored as
        ``.ngc`` (``core.gcode_converter``: ``E`` -> ``A``, Marlin M-codes,
        ``start 60 200`` -> ``o<start> call [60] [200]`` for a macro in
        ``macros/``). An ``.ngc`` is stored as it is.

        ``background``: convert on a thread and return at once — a big
        print takes a while on a small host; the listing shows the file
        as ``converting`` until it is written (atomically: LinuxCNC never
        sees half a program).
        """
        import io

        stored, _ = self.save_upload_stream(filename, io.BytesIO(data), macro_names=macro_names, background=background)
        return stored

    # @intent:INT-0132 Manages G-code files in nc_files/
    def write_file(self, filepath: str, content: str, overwrite: bool = True) -> None:
        """A program saved from the editor: Klipper lines typed into a
        ``.ngc`` (``BED_MESH_CALIBRATE``, ``Z_TILT_ADJUST``, ``LINE_PURGE``)
        are made runnable first (``core.ngc_klipper``) — LinuxCNC refuses
        them raw ("Bad character 'b' used")."""
        self._refuse_m_code_name(filepath)
        if filepath.lower().endswith(".ngc"):
            from core.ngc_klipper import fix_klipper_lines

            payload = self._machine_payload()
            content, notes = fix_klipper_lines(
                content, HardwareRecords.adaptive_purge(payload) if payload else None, self._bed(payload))
            for note in notes:
                logger.info("%s: %s", filepath, note)
        super().write_file(filepath, content, overwrite)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def rename(self, source: str, destination: str) -> None:
        self._refuse_m_code_name(destination)
        super().rename(source, destination)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def copy(self, source: str, destination: str) -> None:
        self._refuse_m_code_name(destination)
        super().copy(source, destination)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def _convert_in_background(self, filename: str, src_path: Path, macro_names: Optional[Iterable[str]]) -> None:
        stored = ngc_name(filename)
        started = time.monotonic()
        try:
            with _CONVERSION_SLOT:
                started = time.monotonic()
                self._convert_and_store(filename, src_path, macro_names, in_worker=True)
        except Exception as exc:  # noqa: BLE001 - reported in the listing
            logger.exception("Converting %s failed", filename)
            with _CONVERSIONS_LOCK:
                _CONVERSIONS[stored] = {"started": time.time(), "error": str(exc) or type(exc).__name__}
            return
        finally:
            src_path.unlink(missing_ok=True)
        with _CONVERSIONS_LOCK:
            _CONVERSIONS.pop(stored, None)
        logger.info("Converted %s in %.1f s", filename, time.monotonic() - started)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def _convert_and_store(self, filename: str, src_path: Path, macro_names: Optional[Iterable[str]],
                           in_worker: bool = False) -> str:
        """Convert ``src_path`` and write ``<name>.ngc`` atomically. ``in_worker``:
        in a converter process of its own (``core.gcode_convert_worker``) —
        the background path; small in-process jobs (a calibration test
        print) skip the process start."""
        names = list(macro_names) if macro_names is not None else self._macro_names()
        payload = self._machine_payload()
        retraction = HardwareRecords.firmware_retraction(payload) if payload else None
        # an AMS: the slicer's T<n> become M640 P<n> tool changes
        ams = HardwareRecords.ams(payload) if payload else None
        tool_slots = ams.slot_count if ams is not None else None
        args = (names, self._led_names(payload), self._part_fans(payload), retraction, tool_slots)
        kwargs = dict(velocity_extrusion=self._velocity_extrusion(payload),
                      merge_tolerance=self._merge_tolerance(),
                      purge=HardwareRecords.adaptive_purge(payload) if payload else None,
                      bed=self._bed(payload))
        stored = ngc_name(filename)
        target = self.safe_join(stored)
        if target.exists() and self._is_path_read_only(target):
            raise PermissionError(f"Refusing to overwrite read-only file: {stored}")
        # written next to it and renamed: a reader never gets half a program
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(f".{target.name}.part")
        try:
            if in_worker and CONVERT_IN_WORKER:
                notes, count = self._convert_in_worker(src_path, args, kwargs, part)
            else:
                text = src_path.read_text(encoding="utf-8", errors="replace")
                result = convert(text, *args, **kwargs)
                part.write_bytes(result.text.encode("utf-8"))
                notes, count = [str(n) for n in result.notes[:50]], len(result.notes)
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
        logger.info("Converted %s -> %s (%d note(s))", filename, stored, count)
        for note in notes:
            logger.debug("  %s: %s", stored, note)
        return stored

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _convert_in_worker(src_path: Path, args: tuple[Any, ...], kwargs: Dict[str, Any],
                           part: Path) -> tuple[List[str], int]:
        """Run :mod:`core.gcode_convert_worker`; ``(notes, note count)``."""
        job = pickle.dumps({"source": str(src_path), "args": args, "kwargs": kwargs, "part": str(part)})
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(p for p in sys.path if p))
        try:
            done = subprocess.run([sys.executable, "-m", "core.gcode_convert_worker"], input=job,
                                  capture_output=True, env=env, timeout=WORKER_TIMEOUT_S, check=False)
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError(f"conversion took longer than {WORKER_TIMEOUT_S:.0f} s") from exc
        if done.returncode != 0:
            if done.returncode < 0:
                raise RuntimeError(f"the converter was killed (signal {-done.returncode}; out of memory?)")
            tail = done.stderr.decode("utf-8", errors="replace").strip().splitlines()[-1:] or ["no output"]
            raise RuntimeError(tail[0])
        reply = json.loads(done.stdout or b"{}")
        return list(reply.get("notes") or []), int(reply.get("count") or 0)

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _bed(payload: Optional[Dict[str, Any]]) -> Optional[tuple[float, float, float, float]]:
        """The X / Y travel (xmin, ymin, xmax, ymax) the purge line stays in;
        ``None`` without a machine or limits."""
        limits: Dict[str, tuple[float, float]] = {}
        for axis in (payload or {}).get("axes") or []:
            if not isinstance(axis, dict) or axis.get("id") not in ("x", "y"):
                continue
            lo, hi = axis.get("position_min"), axis.get("position_max")
            if isinstance(hi, (int, float)):
                limits[axis["id"]] = (float(lo) if isinstance(lo, (int, float)) else 0.0, float(hi))
        if len(limits) < 2:
            return None
        return limits["x"][0], limits["y"][0], limits["x"][1], limits["y"][1]

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _merge_tolerance() -> float:
        """The machine-wide setting ``slicer.merge_tolerance`` (mm), within
        0 .. MERGE_TOLERANCE_MAX_MM; the default when unset or not a number."""
        from core.path_merge import MERGE_TOLERANCE_MAX_MM, MERGE_TOLERANCE_MM
        from core.ui_settings_reader import read_ui_setting

        value = read_ui_setting("slicer.merge_tolerance", MERGE_TOLERANCE_MM)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return MERGE_TOLERANCE_MM
        return min(max(float(value), 0.0), MERGE_TOLERANCE_MAX_MM)

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _machine_payload() -> Optional[Dict[str, Any]]:
        """The active machine's ``hardware.json``; ``None`` without one."""
        import json

        from core.calibration_file import CalibrationFile, calibration_path, overlay_payload

        path = paths.default_machine_hardware_json()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(payload, dict):
            return None
        # the calibrated retraction (Calibration tab) for G10 / G11
        return overlay_payload(payload, CalibrationFile(calibration_path(path.parent)).values())

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _velocity_extrusion(payload: Optional[Dict[str, Any]]) -> bool:
        """The machine's HAL does velocity extrusion (core.velocity_extrusion:
        a Remora extruder through the extruder component) — asked of the HAL
        compiler (the system service, where uploads are converted); ``False``
        without a machine or the compiler (A on every move, as before)."""
        if payload is None:
            return False
        try:
            from services.halcompiler.HalAssembler import HalAssembler
        except ImportError:
            return False
        try:
            return HalAssembler(payload).velocity_extruder() is not None
        except Exception as exc:  # noqa: BLE001 - a machine that does not compile: as before
            logger.warning(
                "Velocity extrusion check failed; falling back to A-axis extrusion: %s",
                exc,
            )
            return False

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _part_fans(payload: Optional[Dict[str, Any]]) -> Optional[int]:
        """How many part fans ``M106 P<n>`` can reach — counted like
        ``machine_config/m_codes/M182`` (a heater's placeholder fan on the
        heater's own pin does not count); ``None`` without a machine."""
        if payload is None:
            return None

        # @intent:INT-0132 Manages G-code files in nc_files/
        def qualified(pin: object) -> str:
            text = str(pin or "").lstrip("!^~")
            return text if ":" in text else "mcu:" + text

        shared = {str(p) for p in payload.get("duplicate_pin_overrides") or []}
        return sum(1 for f in payload.get("fans") or []
                   if isinstance(f, dict) and f.get("id") and f.get("kind", "part") == "part"
                   and qualified(f.get("pin")) not in shared)

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _led_names(payload: Optional[Dict[str, Any]]) -> List[str]:
        """The active machine's ``[neopixel]`` names, in order (``M150`` /
        ``SET_LED`` -> ``M183``); none without a machine."""
        if payload is None:
            return []
        return [str(led["id"]) for led in payload.get("leds") or [] if isinstance(led, dict) and led.get("id")]

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def _macro_names() -> List[str]:
        """``macros/<name>.ngc`` — what ``start 60 200`` lines may call."""
        try:
            return sorted(p.stem for p in Path(paths.MACROS_DIR).glob("*.ngc"))
        except OSError:
            return []

    #: Loaded by "unload" (the machine backend's empty program) — never deleted.
    EMPTY_PROGRAM = "EmptyProgram.ngc"
    #: Its content: LinuxCNC refuses an empty file ("File ended with no
    #: percent sign") — a %-delimited program that does nothing.
    EMPTY_PROGRAM_TEXT = "%\n(Empty program: loaded to unload the previous one)\n%\n"

    # @intent:INT-0132 Manages G-code files in nc_files/
    def ensure_empty_program(self) -> Path:
        """The empty program's path, (re)written when it is missing or not
        exactly :data:`EMPTY_PROGRAM_TEXT` (an empty or edited file would
        make unloading fail)."""
        path = self.safe_join(self.EMPTY_PROGRAM)
        try:
            current = path.read_text(encoding="utf-8")
        except OSError:
            current = None
        if current != self.EMPTY_PROGRAM_TEXT:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(self.EMPTY_PROGRAM_TEXT, encoding="utf-8", newline="\n")
        return path

    # @intent:INT-0132 Manages G-code files in nc_files/
    def delete_file(self, filename: str, recursive: bool = False) -> None:
        if self.safe_join(filename) == self.safe_join(self.EMPTY_PROGRAM):
            raise PermissionError(f"{self.EMPTY_PROGRAM} is needed to unload programs")
        self.delete(filename, recursive=recursive)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def resolve_program_path(self, filename: str) -> Path:
        return self.safe_join(filename)

    # @intent:INT-0132 Manages G-code files in nc_files/
    def list_program_files(self) -> List[FileMetadata]:
        files = [file for file in self.list_files() if file.path != self.EMPTY_PROGRAM]
        with _CONVERSIONS_LOCK:
            now = time.time()
            for path, state in list(_CONVERSIONS.items()):
                if state["error"] is not None and now - state["started"] > FAILED_SHOWN_S:
                    del _CONVERSIONS[path]
            pending = dict(_CONVERSIONS)
        by_path = {f.path: f for f in files}
        for path, state in pending.items():
            status, message = ("failed", state["error"]) if state["error"] is not None else ("converting", None)
            entry = by_path.get(path)
            if entry is None:  # a new file: listed while it converts
                parent = path.rsplit("/", 1)[0] if "/" in path else None
                entry = FileMetadata(name=path.rsplit("/", 1)[-1], path=path, parent=parent, kind="file")
                files.append(entry)
            entry.status, entry.message = status, message
        return files

    # @intent:INT-0132 Manages G-code files in nc_files/
    @staticmethod
    def conversion_state(path: str) -> Optional[Dict[str, Any]]:
        with _CONVERSIONS_LOCK:
            state = _CONVERSIONS.get(path)
            return dict(state) if state else None
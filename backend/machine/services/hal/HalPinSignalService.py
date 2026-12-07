"""HAL pin / signal reader (the Debug page's pin tree).

The hardware pin set is static while LinuxCNC is running —
components are created at startup and never change — so reading
them through ``hal`` on every request is wasted work. This service
therefore caches the mapped :class:`HalLayoutResponse` after the
first read and returns the cached object forever after
(:meth:`HalPinSignalService.get_layout`).

:meth:`_read_pins_from_linuxcnc` and :meth:`_read_signals_from_linuxcnc`
shell out to ``halcmd show pin`` / ``halcmd show sig`` on a real
LinuxCNC install. When ``halcmd`` isn't on ``PATH`` (dev machines,
tests — no real HAL) both fall back to a hardcoded mock
representation (boolean and float pins) mirroring what real
introspection would produce, matching how the rest of the app
degrades to its mock hardware layer.
"""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
from typing import Any, List, Optional

from dtos.pins.HalPin import HalDirection
from dtos.pins.MachineHalPin import MachineHalPin
from dtos.pins.MachineSignal import MachineHalSignal
from hardware import hal
from mappers.HalMapper import HalMapper
from models.HalModels import HalLayoutResponse, HalPinResource

logger = logging.getLogger("backend.services.hal_pin_signal")


# @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
def _mock_pin(name: str, comp: str, value, direction: HalDirection, doc: str = "") -> MachineHalPin[Any]:
    """Shorthand for building a mock :class:`MachineHalPin`.

    Used as the dev/test fallback when ``halcmd`` isn't on ``PATH``
    (no real LinuxCNC/HAL on this machine) — see the fallback branches
    in :meth:`HalPinSignalService._read_pins_from_linuxcnc` and
    :meth:`HalPinSignalService._read_signals_from_linuxcnc`.
    """
    return MachineHalPin(
        value=value,
        pin=name,
        component_name=comp,
        description=doc,
        direction=direction,
    )


# @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
def _mock_pins() -> List[MachineHalPin[Any]]:
    """A realistic, hardcoded mix of bit/float pins in both directions."""
    return [
        # OUT pins (writers) — right-hand palette
        _mock_pin("spindle-on", "motion", True, HalDirection.OUT, "Spindle forward command from the trajectory planner"),
        _mock_pin("spindle-speed-out", "motion", 1200.0, HalDirection.OUT, "Commanded spindle speed [RPM]"),
        _mock_pin("coolant-mist", "motion", False, HalDirection.OUT, "Mist coolant command"),
        _mock_pin("x-pos-cmd", "axis", 0.0, HalDirection.OUT, "X axis commanded position [mm]"),
        _mock_pin("feed-cmd", "motion", 0.0, HalDirection.OUT, "Commanded feed rate [mm/min]"),
        _mock_pin("at-speed", "spindle", False, HalDirection.OUT, "VFD feedback: spindle reached the commanded speed"),
        # IN pins (readers) — left-hand palette
        _mock_pin("spindle-at-speed", "motion", False, HalDirection.IN, "Motion controller reads the at-speed feedback"),
        _mock_pin("x-pos-fb", "spindle", 0.0, HalDirection.IN, "Drive-side X axis position input [mm]"),
        _mock_pin("estop-in", "iocontrol", True, HalDirection.IN, "Physical E-STOP chain state (True = released)"),
        _mock_pin("spindle-brake-in", "spindle", False, HalDirection.IN, "Spindle brake engage request from hardware"),
        _mock_pin("toolchanger-ready", "toolchanger", False, HalDirection.IN, "Toolchanger is ready to accept a change"),
    ]


# @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
def _mock_signals(pins: List[MachineHalPin[Any]]) -> List[MachineHalSignal[Any]]:
    """Two pre-wired signals matching :func:`_mock_pins`, so the
    editor's middle column renders meaningful content in dev/test."""
    pins_by_name = {p.get_pin_name(): p for p in pins}
    try:
        return [
            MachineHalSignal(
                name="spindle-at-speed-sig",
                source=pins_by_name["at-speed"],
                targets=(pins_by_name["spindle-at-speed"],),
                description="VFD at-speed feedback routed into the motion controller",
            ),
            MachineHalSignal(
                name="x-position-sig",
                source=pins_by_name["x-pos-cmd"],
                targets=(pins_by_name["x-pos-fb"],),
                description="X axis command routed to the drive's position input",
            ),
        ]
    except KeyError:
        # `pins` didn't come from `_mock_pins()` (e.g. a caller passed
        # its own list) — nothing to wire signals to.
        return []




#: A guard for a HAL that is already dead: halcmd writing to a file never
#: blocks, so a live one always finishes well before this.
HALCMD_TIMEOUT_S = 10.0


# @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
def halcmd_show(what: str, timeout_s: float = HALCMD_TIMEOUT_S) -> str:
    """``halcmd show <what>`` (``pin`` / ``sig``) through a temporary file,
    never a pipe.

    halcmd holds the HAL mutex for the whole listing and prints while it
    holds it. Into a pipe, a listing over the 64 KiB pipe buffer (1264
    pins: 71,900 bytes) blocks halcmd in ``write()`` until a Python thread
    drains the pipe — but that thread needs the GIL, and a thread in
    ``hal.get_value()`` (the dashboard snapshot) spins on the HAL mutex
    *holding* the GIL: halcmd, HAL and the whole backend hang ("offline").
    A regular file never blocks, so halcmd always finishes and releases
    the mutex. Do not kill a halcmd that hangs on a pipe: it would leave
    the mutex locked until LinuxCNC restarts.
    """
    with tempfile.TemporaryFile(mode="w+") as out:
        subprocess.run(
            ["halcmd", "show", what], stdout=out, stderr=subprocess.DEVNULL, check=True, timeout=timeout_s,
        )
        out.seek(0)
        return out.read()

class HalPinSignalService:
    """Reads (once) and caches the HAL pin/signal layout for the visual editor."""

    def __init__(self) -> None:
        self._layout_cache: Optional[HalLayoutResponse] = None

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def get_layout(self) -> HalLayoutResponse:
        """Return the full editor layout, reading hardware at most once.

        The first call delegates to :meth:`_build_layout`; every
        later call short-circuits on ``self._layout_cache``.
        """
        if self._layout_cache is None:
            self._layout_cache = self._build_layout()
            logger.info(
                "HAL layout cached: %d IN pins, %d OUT pins, %d signals",
                len(self._layout_cache.in_pins),
                len(self._layout_cache.out_pins),
                len(self._layout_cache.signals),
            )
        return self._layout_cache

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def read_pin_states(self) -> List[HalPinResource]:
        """Every pin with its *current* value — a fresh ``halcmd show pin``
        on each call, never the cached editor layout (whose values are
        frozen at its first build)."""
        return [HalMapper.to_pin_resource(pin) for pin in self._read_pins_from_linuxcnc()]

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def reset_cache(self) -> None:
        """Drop the cached layout (used by tests and future reload flows)."""
        self._layout_cache = None

    # ------------------------------------------------------------------ #
    # Internal assembly                                                   #
    # ------------------------------------------------------------------ #

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def _build_layout(self) -> HalLayoutResponse:
        """Read pins + signals from the (stubbed) HAL and map them.

        The pin set is read exactly once and handed to the signal
        reader so both halves of the layout describe the same pin
        objects (and a layout build costs a single introspection
        pass).
        """
        pins = self._read_pins_from_linuxcnc()
        signals = self._read_signals_from_linuxcnc(pins)
        return HalMapper.to_layout(pins, signals)

    # ------------------------------------------------------------------ #
    # LinuxCNC introspection stubs                                        #
    # ------------------------------------------------------------------ #

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def _read_pins_from_linuxcnc(self) -> List[MachineHalPin[Any]]:
        """Reads all pins, types, directions, and values from LinuxCNC via halcmd.

        Falls back to a hardcoded mock pin set when ``halcmd`` isn't
        available (no real LinuxCNC/HAL on this machine — the normal
        case in dev and in tests), mirroring how the rest of the app
        degrades to its mock hardware layer.
        """
        pins: List[MachineHalPin[Any]] = []

        try:
            raw = halcmd_show("pin")
        except (subprocess.SubprocessError, OSError):
            return _mock_pins()

        # Matches lines like:
        # 5  bit   OUT   TRUE  motion.spindle-on
        # 5  float IN    0.0   motion.spindle-speed-in
        pattern = re.compile(
            r"^\s*\d+\s+(?P<type>\w+)\s+(?P<dir>IN|OUT|I/O)\s+(?P<val>\S+)\s+(?P<name>\S+)"
        )

        for line in raw.splitlines():
            m = pattern.match(line)
            if not m:
                continue

            d = m.groupdict()
            full_name = d["name"]
            raw_type = d["type"].lower()
            raw_val = d["val"]

            # Parse value
            val: bool | float | int | str
            if raw_type == "bit":
                val = raw_val.upper() in ("TRUE", "1")
            elif raw_type == "float":
                try:
                    val = float(raw_val)
                except ValueError:
                    val = 0.0
            elif raw_type in ("s32", "u32"):
                try:
                    val = int(raw_val)
                except ValueError:
                    val = 0
            else:
                val = raw_val

            direction = HalDirection.IN if d["dir"] == "IN" else HalDirection.OUT

            parts = full_name.split(".", 1)
            comp_prefix = parts[0] if len(parts) > 1 else "hal"
            short_name = parts[1] if len(parts) > 1 else full_name

            pins.append(
                MachineHalPin(
                    component_name=comp_prefix,
                    pin=short_name,
                    value=val,
                    direction=direction,
                    description=f"{d['type']} pin ({full_name})"
                )
            )

        return pins

    # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
    def _read_signals_from_linuxcnc(
            self, pins: Optional[List[MachineHalPin[Any]]] = None
    ) -> List[MachineHalSignal[Any]]:
        """Reads all signals and their connected source/target pins."""
        if pins is None:
            pins = self._read_pins_from_linuxcnc()

        # Index pins by full component.pin and short name
        pins_by_key = {}
        for p in pins:
            # Resolve either p.name or p.pin safely
            pin_name = getattr(p, "pin", getattr(p, "name", None))
            comp_name = getattr(p, "component_name", None)

            if hasattr(p, "get_pin_name"):
                pins_by_key[p.get_pin_name()] = p

            if pin_name:
                pins_by_key[pin_name] = p
                if comp_name:
                    pins_by_key[f"{comp_name}.{pin_name}"] = p

        try:
            raw = halcmd_show("sig")
        except (subprocess.SubprocessError, OSError):
            return _mock_signals(pins)

        signals: List[MachineHalSignal[Any]] = []
        current_sig_name: Optional[str] = None
        source_pin: Optional[MachineHalPin[Any]] = None
        target_pins: List[MachineHalPin[Any]] = []

        # @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
        def _flush():
            nonlocal current_sig_name, source_pin, target_pins
            if current_sig_name and (source_pin or target_pins):
                signals.append(
                    MachineHalSignal(
                        name=current_sig_name,
                        source=source_pin,
                        targets=tuple(target_pins),
                        description=f"HAL signal {current_sig_name}",
                    )
                )
            current_sig_name = None
            source_pin = None
            target_pins = []

        # Matches signal header: bit TRUE sig-name
        sig_header = re.compile(r"^\s*(bit|float|s32|u32)\s+\S+\s+(\S+)", re.IGNORECASE)
        # Matches connections: <== comp.pin (source) or ==> comp.pin (target)
        pin_link = re.compile(r"^\s*(<==|==>|<=>)\s+(\S+)")

        for line in raw.splitlines():
            header_m = sig_header.match(line)
            if header_m:
                _flush()
                current_sig_name = header_m.group(2)
                continue

            link_m = pin_link.match(line)
            if link_m and current_sig_name:
                arrow, full_pin_name = link_m.groups()
                short_name = full_pin_name.split(".", 1)[-1]
                matched = pins_by_key.get(full_pin_name) or pins_by_key.get(short_name)

                if matched:
                    if arrow in ("<==", "<=>"):
                        source_pin = matched
                    else:
                        target_pins.append(matched)

        _flush()
        return signals


# Singleton Provider
_SERVICE_INSTANCE = None


# @intent:INT-0058 The Debug tab reads HAL once for the layout and samples chosen pins on demand
def get_hal_pin_signal_service() -> HalPinSignalService:
    global _SERVICE_INSTANCE
    if _SERVICE_INSTANCE is None:
        _SERVICE_INSTANCE = HalPinSignalService()
    return _SERVICE_INSTANCE

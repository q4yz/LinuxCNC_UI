"""Tools, temperature sensors, and fans assembly for ``hardware.json`` v2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.machineconfig import MachineConfigGraph

from .hwjson_ids import _fan_id, _fmt_float, _heater_id, _temperature_sensor_id
from .parser.naming import split_pin

#: The host monitor's CPU temperature pin (Remora-m8p RPiMonitor).
HOST_TEMP_PIN = "rpi-monitor.cpu-temp"


@dataclass
class ToolsAssembly:
    """Compiled tools, temperature sensors, fans, and auto duplicate-pin overrides."""

    tools: list[dict[str, Any]]
    temperature_sensors: list[dict[str, Any]]
    fans: list[dict[str, Any]]
    auto_duplicate_pin_overrides: set[str]


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _friendly_tool_name(tool_id: str, tool_type: str) -> str:
    """Return the operator-facing chip label for a tool entry.

    The frontend ToolPanel renders this string verbatim in the
    header chip row. The id remains the canonical machine handle;
    the name is purely cosmetic and can be edited later via a
    profile override without touching the graph.
    """
    # Strip the ``heater_`` prefix that the canonical id carries so
    # the operator sees ``bed`` rather than ``heater_bed`` on the
    # chip. SpindleDigital tools get a parenthetical so two spindles on
    # one machine are visually distinguishable.
    bare = tool_id
    if bare.startswith("heater_"):
        bare = bare[len("heater_"):]
    if tool_type == "spindle_analog":
        return f"{bare.replace('_', ' ').title()} (Analog)"
    if tool_type == "spindle_digital":
        return f"{bare.replace('_', ' ').title()} (Digital)"
    return bare.replace("_", " ").title()


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _tool_payload_from_heater(heater_section: str, h) -> dict[str, Any]:
    """Build a Tool entry from a Klipper heater-shaped section.

    ``[extruder]`` becomes ``type: "extruder"``; everything else
    (``[heater_bed]``, ``[heater_generic]``, ...) becomes
    ``type: "heated_bed"``. The id stays the canonical
    ``_heater_id`` form so existing references (PID alias mapping,
    HAL wiring) keep working unchanged.

    The ``sensor`` and ``fan`` fields are string references the
    cross-reference validator resolves into ``temperature_sensors``
    and ``fans`` respectively — neither record is embedded in the
    tool entry.
    """
    is_extruder = heater_section == "extruder" or heater_section.startswith("extruder")
    tool_type = "extruder" if is_extruder else "heated_bed"
    tool_id = _heater_id(heater_section)
    return {
        "id": tool_id,
        "name": _friendly_tool_name(tool_id, tool_type),
        "type": tool_type,
        "sensor": _temperature_sensor_id(heater_section),
        "heater_pin": h.heater_pin,
        "fan": _fan_id(heater_section) if h.heater_pin else None,
        "control": h.control,
        "min_temp": h.min_temp,
        "max_temp": h.max_temp,
        # Carried for the HAL compiler (heater.md § 3 emits these as
        # the loop's INI section); the UI ignores them.
        "pid_kp": _fmt_float(getattr(h, "pid_Kp", None)),
        "pid_ki": _fmt_float(getattr(h, "pid_Ki", None)),
        "pid_kd": _fmt_float(getattr(h, "pid_Kd", None)),
        "max_power": _fmt_float(getattr(h, "max_power", None)),
        "min_extrude_temp": _fmt_float(getattr(h, "min_extrude_temp", None)),
        "pressure_advance": _fmt_float(getattr(h, "pressure_advance", None)) or None,
        "pressure_advance_smooth_time": (
            _fmt_float(getattr(h, "pressure_advance_smooth_time", None)) if getattr(h, "pressure_advance", 0) else None),
        "filament_diameter": _fmt_float(getattr(h, "filament_diameter", None)),
        "nozzle_diameter": _fmt_float(getattr(h, "nozzle_diameter", None)),
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _tool_payload_from_spindle_analog(spindle) -> dict[str, Any]:
    """Build a Tool entry for the ``[spindle_analog]`` section.

    Analog spindle — no RPM feedback path. The ToolPanel renders
    the analog card (Set Speed + Enable / Disable) and the HAL
    generator wires ``pwm_pin`` + ``enable_pin`` onto a Remora PWM
    module.
    """
    return {
        "id": "spindle_analog",
        "name": _friendly_tool_name("spindle_analog", "spindle_analog"),
        "type": "spindle_analog",
        "pwm_pin": spindle.pwm_pin,
        "enable_pin": spindle.enable_pin,
        "min_rpm": spindle.min_rpm,
        "max_rpm": spindle.max_rpm,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _tool_payload_from_spindle_digital(spindle_id: str, spindle) -> dict[str, Any]:
    """Build a Tool entry for one ``[spindle ...]`` section.

    Digital spindle — declares **pins**, not a protocol
    (`.agent/component/digital_spindle.md` § 2): the `<mcu_id>:`
    prefix on each pin says which controller (a VFD on RS-485, an
    EtherCAT drive, ...) carries it, and only that MCU's router
    mapper — not this component — knows how the pin becomes real
    HAL. The runtime's own ``SpindleDigitalMapper`` addresses this
    tool by a fixed naming convention off its ``id`` suffix
    (``spindle-at-speed<suffix>`` etc.) and never reads these pin
    fields; they exist purely as routing data for the HAL compiler.

    ``spindle_id`` is the canonical id (``spindle_digital`` for the
    bare ``[spindle]`` form, ``spindle_digital_test`` for
    ``[spindle test]``, ...). Each instance gets its own tool
    record so the runtime can address them independently.
    """
    return {
        "id": spindle_id,
        "name": _friendly_tool_name(spindle_id, "spindle_digital"),
        "type": "spindle_digital",
        "min_rpm": spindle.min_rpm,
        "max_rpm": spindle.max_rpm,
        "spindle_number": spindle.spindle_number,
        "rpm_scale": spindle.rpm_scale,
        "run_pin": spindle.run_pin,
        "reverse_pin": spindle.reverse_pin,
        "speed_pin": spindle.speed_pin,
        "speed_fb_pin": spindle.speed_fb_pin,
        "at_speed_pin": spindle.at_speed_pin,
        "fault_pin": spindle.fault_pin,
        "is_connected_pin": spindle.is_connected_pin,
        "error_count_pin": spindle.error_count_pin,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _temperature_sensor_payload(heater_section: str, h) -> dict[str, Any]:
    """Build a temperature sensor entry from the heater's sensor_pin + sensor_type."""

    return {
        "id": _temperature_sensor_id(heater_section),
        "pin": h.sensor_pin,
        "type": h.sensor_type,
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _standalone_sensor_payload(graph: MachineConfigGraph, sensor) -> dict[str, Any]:
    """``[temperature_sensor NAME]`` -> ``temperature_sensors[]``. The
    pin-less kinds get the pin they read: the host monitor's HAL pin, or
    the Remora board (its MCU id) whose own temperature is read."""
    pin = sensor.sensor_pin
    if sensor.sensor_type == "temperature_host":
        pin = HOST_TEMP_PIN
    elif sensor.sensor_type == "temperature_mcu":
        pin = next(
            (mcu_id for mcu_id, mcu in graph.mcus.items() if getattr(mcu, "connection", None) == "remora-spi"),
            next(iter(graph.mcus), "mcu"),
        )
    record: dict[str, Any] = {"id": sensor.name, "pin": pin, "type": sensor.sensor_type}
    if sensor.thermal_zone is not None:
        record["thermal_zone"] = sensor.thermal_zone
    return record


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _fan_payload(heater_section: str, h) -> dict[str, Any]:
    """Build a fan entry from a heater's heater_pin.

    The fan id is conventional (``fan_<heater_id>``). ``kind: "part"``
    — this placeholder is operator/G-code commandable, same as a real
    dedicated ``[fan]`` section (`.agent/component/fan.md`), just
    piggybacking on the heater's own output pin.
    """
    return {
        "id": _fan_id(heater_section),
        "pin": h.heater_pin,
        "kind": "part",
    }


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _standalone_fan_payload(fan_section: str, fan) -> dict[str, Any]:
    """Build a fan entry from a dedicated ``[fan]`` Klipper section.

    The id is the canonical ``derive_fan_name(section_header)`` form
    (``fan``, ``fan_generic``, ``fan_generic_part_cooling``, ...). The
    runtime Python controllers address the fan by this id; the
    ``_fan_id`` helper (heater-derived) is reserved for fans that
    piggyback on a heater's ``heater_pin``.

    ``kind: "part"`` — operator/G-code commandable
    (`.agent/component/fan.md`'s "part" kind); `FanHalMapper` gives it
    its own direct pin route and `webgui_connections.hal` binding
    regardless of whether any heater also references it.
    """
    payload: dict[str, Any] = {
        "id": fan.name or fan_section,
        "pin": fan.pin,
        "kind": "part",
    }
    if fan.max_power is not None:
        # ``max_power`` (0.0–1.0) is the PWM duty-cycle ceiling. The
        # Remora board JSON uses an 8-bit ``pwm_max`` field; the
        # ``config_txt`` generator reads ``max_power`` and scales it.
        # Persisting it here lets the runtime reconstruct the same
        # mapping without re-reading ``config.txt``.
        payload["max_power"] = round(float(fan.max_power), 4)
    if fan.shutdown_speed is not None:
        payload["shutdown_speed"] = round(float(fan.shutdown_speed), 4)
    return payload


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _heater_fan_payload(heater_fan_section: str, heater_fan) -> dict[str, Any]:
    """Build a fan entry from a ``[heater_fan <name>]`` Klipper section.

    ``kind: "heater"`` — never operator/G-code commandable; the HAL
    wires it straight off the referenced heater's own sensor reading
    (`.agent/component/fan.md` § 3's "kind: heater" chain), so unlike
    every other fan it gets no `webgui_connections.hal` binding at
    all. ``heater`` resolves the *raw* Klipper heater section name
    (`"extruder"`, `"heater_bed"`, ...) to this compiler's canonical
    tool id via :func:`_heater_id` — the same resolution every other
    heater cross-reference in this file already goes through.
    """
    payload: dict[str, Any] = {
        "id": heater_fan.name or heater_fan_section,
        "pin": heater_fan.pin,
        "kind": "heater",
        "heater": _heater_id(heater_fan.heater),
    }
    if heater_fan.heater_temp is not None:
        payload["heater_temp"] = round(float(heater_fan.heater_temp), 4)
    if heater_fan.fan_speed is not None:
        payload["fan_speed"] = round(float(heater_fan.fan_speed), 4)
    if heater_fan.max_power is not None:
        payload["max_power"] = round(float(heater_fan.max_power), 4)
    if heater_fan.shutdown_speed is not None:
        payload["shutdown_speed"] = round(float(heater_fan.shutdown_speed), 4)
    return payload


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _common_fan_fields(payload: dict[str, Any], fan) -> dict[str, Any]:
    if fan.max_power is not None:
        payload["max_power"] = round(float(fan.max_power), 4)
    if fan.shutdown_speed is not None:
        payload["shutdown_speed"] = round(float(fan.shutdown_speed), 4)
    return payload


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _controller_fan_payload(fan) -> dict[str, Any]:
    """``[controller_fan <name>]`` -> ``kind: "controller"``: runs while
    the motors are enabled (`.agent/component/fan.md`)."""
    payload: dict[str, Any] = {
        "id": fan.name, "pin": fan.pin, "kind": "controller",
        "fan_speed": round(float(fan.fan_speed), 4),
        "idle_speed": round(float(fan.fan_speed if fan.idle_speed is None else fan.idle_speed), 4),
        "idle_timeout": round(float(fan.idle_timeout), 4),
    }
    return _common_fan_fields(payload, fan)


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def _temperature_fan_payload(fan) -> dict[str, Any]:
    """``[temperature_fan <name>]`` -> ``kind: "temperature"``: switched by
    its own sensor (``temperature_sensors[]`` id ``<name>``)."""
    payload: dict[str, Any] = {
        "id": fan.name, "pin": fan.pin, "kind": "temperature", "sensor": fan.sensor,
        "target_temp": round(float(fan.target_temp), 4), "max_delta": round(float(fan.max_delta), 4),
        "min_speed": round(float(fan.min_speed), 4), "max_speed": round(float(fan.max_speed), 4),
    }
    return _common_fan_fields(payload, fan)


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def build_tools_and_fans(graph: MachineConfigGraph) -> ToolsAssembly:
    """Assemble ``tools[]``, ``temperature_sensors[]``, ``fans[]``, and auto pin overrides."""
    # Tool records — one per Klipper heater-shaped section plus one
    # per spindle variant. The temperature_sensors[] and fans[]
    # top-level lists keep getting seeded from heater-shaped
    # sections so the chart and the runtime fan registry don't
    # regress.
    tool_records: list[dict[str, Any]] = []
    temperature_sensor_records: list[dict[str, Any]] = []
    fan_records: list[dict[str, Any]] = []
    # A heater's auto-derived "fan" (below) always shares its own
    # heater_pin — real (one physical output can't drive two logical
    # signals), but the *compiler's* doing, not the operator's
    # (W_FAN_SHARES_HEATER_PIN warns, never blocks). The assembler
    # itself never silently merges a physical-pin collision without
    # explicit permission (`HalAssembler._merge_override_duplicates` —
    # by design, so a genuine operator typo is never silently
    # papered over) — so since the compiler is the one creating this
    # particular collision, the compiler is also the one that has to
    # supply the permission, the same way an operator would by hand.
    # Without this, the heater's own PID output and its placeholder
    # fan route as two independent `config.txt` PWM modules pointing
    # at one physical pin — invalid firmware, not just cosmetic.
    auto_duplicate_pin_overrides: set[str] = set()
    for heater_section, heater in graph.heaters.items():
        tool_records.append(_tool_payload_from_heater(heater_section, heater))
        if heater.sensor_pin:
            temperature_sensor_records.append(
                _temperature_sensor_payload(heater_section, heater)
            )
        if heater.heater_pin:
            fan_records.append(_fan_payload(heater_section, heater))
            mcu_id, pin_id = split_pin(heater.heater_pin)
            if pin_id is not None:
                auto_duplicate_pin_overrides.add(f"{mcu_id or 'mcu'}:{pin_id}")
    # ``[temperature_sensor NAME]``: a reading no heater claims, shown in
    # the temperature plot (`.agent/component/temperature_sensor.md`).
    for sensor in graph.temperature_sensors.values():
        temperature_sensor_records.append(_standalone_sensor_payload(graph, sensor))
    if graph.spindle_analog is not None:
        tool_records.append(_tool_payload_from_spindle_analog(graph.spindle_analog))
    for spindle_id, spindle in graph.spindle_digitals.items():
        tool_records.append(
            _tool_payload_from_spindle_digital(spindle_id, spindle)
        )

    # Standalone fan sections (``[fan]``, ``[fan_generic foo]``) become
    # their own ``fans`` records keyed by the canonical id. The id is
    # what the runtime Python controllers address symbolically, so
    # naming is the contract.
    for fan_section, fan in graph.fans.items():
        fan_records.append(_standalone_fan_payload(fan_section, fan))

    # ``[heater_fan <name>]`` sections land in the same ``fans[]`` list
    # (``kind: "heater"`` is the discriminator) so `tools[].fan` /
    # cross-reference validation stays a single mechanism — they just
    # never get referenced by a tool the way a "part" fan is.
    for heater_fan_section, heater_fan in graph.heater_fans.items():
        fan_records.append(_heater_fan_payload(heater_fan_section, heater_fan))
    # [controller_fan] / [temperature_fan]: HAL-managed as well
    for controller_fan in graph.controller_fans.values():
        fan_records.append(_controller_fan_payload(controller_fan))
    for temperature_fan in graph.temperature_fans.values():
        fan_records.append(_temperature_fan_payload(temperature_fan))

    return ToolsAssembly(
        tools=tool_records,
        temperature_sensors=temperature_sensor_records,
        fans=fan_records,
        auto_duplicate_pin_overrides=auto_duplicate_pin_overrides,
    )

"""Generate ``hardware.json`` — the backend's high-level hardware overview.

``hardware.json`` is the canonical record of every pin, stepper,
driver, tool, sensor, endstop, and fan the backend knows about.
It is derived from the parsed Klipper graph at compile time and
consumed by everything that needs to query the hardware
(deployment tools, the console, future Remora firmware flasher)
without parsing the raw config again.

The payload conforms to the ``hardware.json`` v2 model in
:mod:`backend.models.machineconfig.HardwareJsonModels`. Domain assembly
is decomposed across ``hwjson_ids``, ``hwjson_motion``, ``hwjson_tools``,
``hwjson_mcus``, and ``hwjson_features``; this module orchestrates those
stages, validates the assembled payload, and writes it to disk.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from models.machineconfig import MachineConfigGraph
from models.machineconfig.HardwareJsonModels import (
    HardwareJson as _HardwareJsonModel,
    to_dict as _model_to_dict,
)

from .hwjson_features import build_feature_fields
from .hwjson_ids import _fmt_float
from .hwjson_mcus import build_mcu_inventory
from .hwjson_motion import append_extruder_motion, build_stepper_motion
from .hwjson_tools import build_tools_and_fans
from .parser.errors import MissingEstopSectionError

logger = logging.getLogger("backend.services.machineconfig.hardware_json_generator")


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def build_hardware_json(
    graph: MachineConfigGraph,
    machine_name: str,
) -> dict[str, Any]:
    """Build the hardware.json v2 payload from a parsed Klipper graph.

    Walks the graph, derives ids for every entity, emits one endstop
    record per switch (with the inferred ``type`` for the runtime),
    and lets the strict :class:`HardwareJson` model validate the
    cross-references.

    Raises :class:`pydantic.ValidationError` if any reference is
    unresolved. The exception handler in the router converts that
    into the structured 400 envelope for the toast channel.

    Raises :class:`MissingEstopSectionError` when ``graph.estop`` is
    ``None`` — this is deliberately where "every machine configuration
    must declare exactly one [estop] section" is enforced, not in
    :class:`MachineConfigParser` itself. Raw section-level parsing
    (and its ~60 narrowly-scoped grammar tests) stays lenient; this
    function is "assemble the complete, deployable machine", the same
    layer :class:`MachineValidator`'s ``E_NO_MCU`` rule already lives
    at for the analogous "machine has no MCU at all" case. The "at
    most one" half needs no code at all — :mod:`configparser`'s own
    strict duplicate-section check already rejects a second bare
    ``[estop]``.
    """

    if graph.estop is None:
        raise MissingEstopSectionError()

    motion = build_stepper_motion(graph)
    tools = build_tools_and_fans(graph)
    append_extruder_motion(graph, motion, tools.tools)
    mcus = build_mcu_inventory(graph)
    features = build_feature_fields(graph, motion.axes)

    # Validate the structured payload against the strict model.
    # The cross-reference validator runs here and surfaces any
    # unresolved id as a single ValueError with the full list.
    payload = {
        "version": "2.2",
        "machine": machine_name,
        "source": "KlipperToLinuxCNCCompiler",
        "kinematics": graph.printer.kinematics if graph.printer else "cartesian",
        "hal_type": mcus.hal_type,
        "max_velocity": _fmt_float(getattr(graph.printer, "max_velocity", None)),
        "max_accel": _fmt_float(getattr(graph.printer, "max_accel", None)),
        "max_z_velocity": _fmt_float(getattr(graph.printer, "max_z_velocity", None)),
        "max_z_accel": _fmt_float(getattr(graph.printer, "max_z_accel", None)),
        **features,
        "axes": motion.axes,
        "joints": motion.joints,
        "drivers": motion.drivers,
        "endstops": motion.endstops,
        "tools": tools.tools,
        "temperature_sensors": tools.temperature_sensors,
        "fans": tools.fans,
        "mcus": mcus.mcus,
        "duplicate_pin_overrides": sorted(
            graph.duplicate_pin_overrides | tools.auto_duplicate_pin_overrides
        ),
    }

    model = _HardwareJsonModel.model_validate(payload)
    serialised = _model_to_dict(model)

    logger.info(
        "hardware.json v2: %d axes, %d joints, %d drivers, %d endstops, "
        "%d tools, %d temperature_sensors, %d fans",
        len(motion.axes),
        len(motion.joints),
        len(motion.drivers),
        len(motion.endstops),
        len(tools.tools),
        len(tools.temperature_sensors),
        len(tools.fans),
    )
    return serialised


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def write_hardware_json(
    path: Path,
    graph: MachineConfigGraph,
    machine_name: str,
) -> None:
    """Write hardware.json to disk."""
    payload = build_hardware_json(graph, machine_name)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


__all__ = ["build_hardware_json", "write_hardware_json"]

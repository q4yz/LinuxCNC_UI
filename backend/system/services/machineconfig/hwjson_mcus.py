"""MCU inventory and ``hal_type`` assembly for ``hardware.json`` v2."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from models.machineconfig import MachineConfigGraph


@dataclass
class McuAssembly:
    """Compiled MCU inventory and top-level ``hal_type``."""

    hal_type: str
    mcus: list[dict[str, Any]]


# @intent:INT-0078 hardware.json is generated from the parsed graph as the backends' one hardware overview
def build_mcu_inventory(graph: MachineConfigGraph) -> McuAssembly:
    """Extract ``hal_type`` and build ``mcus[]`` from ``graph``."""
    # HAL type from the MCU section if present. With multi-MCU the
    # decision collapses to "remora" if any remora transport is
    # declared, otherwise the first declared MCU's transport (which
    # the HAL generator maps to "parallel" via
    # :func:`connection_to_hal_type`). The legacy back-compat
    # property :attr:`MachineConfigGraph.mcu` returns the first
    # entry, which matches the historical single-MCU flow.
    hal_type = "remora"
    primary_mcu = graph.mcu if hasattr(graph, "mcu") else None
    if primary_mcu is not None:
        hal_type = getattr(primary_mcu, "hal_type", "remora")

    # Multi-MCU inventory — every declared section becomes an
    # :class:`McuInfo` record. ``connection`` is the discriminator
    # consumers branch on (no derived ``is_remora`` flag). ``board``
    # and the RS-485 serial trio are surfaced exactly as declared —
    # absent serial keys stay out of the payload so the vfdmod
    # router applies its documented defaults. The list is empty when
    # the profile declares no MCU at all (back-compat: a v2 consumer
    # that never added the field sees ``[]``).
    mcu_records: list[dict[str, Any]] = []
    for name, mcu in graph.mcus.items():
        mcu_record: dict[str, Any] = {
            "id": name,
            "connection": mcu.connection,
            "interface": mcu.interface,
            "board": mcu.board,
        }
        if mcu.baud_rate is not None:
            mcu_record["baud_rate"] = mcu.baud_rate
        if mcu.node_id is not None:
            mcu_record["node_id"] = mcu.node_id
        if mcu.parity is not None:
            mcu_record["parity"] = mcu.parity
        # Board-side reset pin + host side of a remora-spi link — only
        # what was declared.
        for key in (
            "board_reset_pin", "spi_freq", "spi_clk_div", "pru_base_freq", "step_rate",
            "spi_cs_pin", "spi_cs_chip", "reset_pin", "reset_chip", "sync_config", "chip",
            "can_bitrate", "can_status_bit", "canbus_uuid", "can_node", "can_hub",
            "mandatory",
        ):
            value = getattr(mcu, key)
            if value is not None:
                mcu_record[key] = value
        mcu_records.append(mcu_record)

    return McuAssembly(hal_type=hal_type, mcus=mcu_records)

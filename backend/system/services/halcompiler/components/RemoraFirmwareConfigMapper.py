"""One Remora MCU's collected firmware modules -> its `config.txt` shape."""

from __future__ import annotations

from typing import Any

#: `config.txt`'s `"Board"` when the MCU declares none — the real
#: reference config (`machine_config/example/ender3/config.txt`) uses
#: this exact name, and `board` is never autofilled onto the MCU
#: record itself (`.agent/component/mcu_spi_remora.md` § 1) — this
#: fallback is `config.txt`-only, not something a `hardware.json`
#: reader would ever see.
DEFAULT_FIRMWARE_BOARD = "BIGTREETECH OCTOPUS"


from models.machineconfig.HardwareJsonModels import McuInfo

class RemoraFirmwareConfigMapper:
    """Builds the `{"Board", "Modules"}` root object for one MCU's `config.txt`."""

    # @intent:INT-0327 One Remora MCU's collected firmware modules -> its config.txt shape
    @staticmethod
    def to_config(mcu: McuInfo | None, modules: list[dict[str, object]]) -> dict[str, Any]:
        config: dict[str, Any] = {"Board": (mcu.board if mcu is not None else None) or DEFAULT_FIRMWARE_BOARD}
        threads = RemoraFirmwareConfigMapper.threads(mcu)
        if threads:
            config["Threads"] = threads
        config["Modules"] = modules
        return config

    # @intent:INT-0327 One Remora MCU's collected firmware modules -> its config.txt shape
    @staticmethod
    def threads(mcu: McuInfo | None) -> list[dict[str, object]]:
        """The firmware `"Threads"` block: the base thread at the MCU's
        `PRU_base_freq` (the same value as the driver line), `[]` when
        none is declared (firmware and driver keep their defaults)."""
        if mcu is None or not mcu.pru_base_freq:
            return []
        return [{"Thread": "Base", "Frequency": mcu.pru_base_freq}]


__all__ = ["DEFAULT_FIRMWARE_BOARD", "RemoraFirmwareConfigMapper"]

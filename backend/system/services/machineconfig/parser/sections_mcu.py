"""MCU section parser: connection types, SPI host, CAN hub/node, RS-485 parity."""

from __future__ import annotations

import configparser
import re
from typing import Any

from machineconfig_schema import (
    ALLOWED_CONNECTION_TYPES,
    REMORA_CAN_HUB_KEYS,
    REMORA_CAN_NODE_KEYS,
    REMORA_SPI_HOST_KEYS,
)
from models.machineconfig import MCU

from .errors import InvalidConnectionError, InvalidValueError
from .naming import chip_for_board
from .primitives import _option_present


class McuSectionsMixin:
    """Mixin parsing ``[mcu]`` and ``[mcu NAME]`` sections."""

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_mcu(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> MCU:
        """Build an :class:`MCU` from an ``[mcu NAME]`` section.

        Only ``connection`` carries a default (``"remora-spi"``, the
        historical single-MCU flow). ``board`` is **never** autofilled:
        LinuxCNC HAL cares about protocols and device paths, not PCB
        names — an absent board stays ``None`` so ``hardware.json``
        doesn't carry a fabricated identity.

        The RS-485 serial trio (``baud_rate`` / ``node_id`` /
        ``parity``) is only accepted on a ``vfd_rs485`` (or legacy
        ``rs485``) MCU — anywhere else it's a typo, not a tuning knob.
        ``board_reset_pin`` is the mirror case: only accepted on a
        ``remora-spi``/``remora-eth`` MCU. The host side of an SPI link
        (``REMORA_SPI_HOST_KEYS``: ``SPI_freq``, ``reset_pin``, ...) only
        on ``remora-spi``, with ``SPI_freq`` / ``SPI_clk_div`` exclusive.
        """
        connection_raw = (
            self._optional_string(section, "connection") or "remora-spi"
        )
        if connection_raw not in ALLOWED_CONNECTION_TYPES:
            raise InvalidConnectionError(
                section_name, connection_raw, ALLOWED_CONNECTION_TYPES
            )
        # An io_board takes the line speed too (no Modbus node / parity).
        serial_keys = ("node_id", "parity") if connection_raw == "io_board" else ("baud_rate", "node_id", "parity")
        if connection_raw not in ("vfd_rs485", "rs485"):
            for key in serial_keys:
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name,
                        key,
                        section[key],
                        "unset — this keyword is only valid on a "
                        "'vfd_rs485' MCU section",
                    )
        if connection_raw not in ("remora-spi", "remora-eth"):
            if self._optional_string(section, "board_reset_pin") is not None:
                raise InvalidValueError(
                    section_name,
                    "board_reset_pin",
                    section["board_reset_pin"],
                    "unset — this keyword is only valid on a "
                    "'remora-spi'/'remora-eth' MCU section",
                )
        if connection_raw != "remora-spi":
            for key in sorted(REMORA_SPI_HOST_KEYS):
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name,
                        key,
                        section[key],
                        "unset — this keyword is only valid on a 'remora-spi' MCU section",
                    )
        for keys, allowed in ((REMORA_CAN_HUB_KEYS, "remora-spi"), (REMORA_CAN_NODE_KEYS, "remora-can")):
            if connection_raw == allowed:
                continue
            for key in sorted(keys):
                if self._optional_string(section, key) is not None:
                    raise InvalidValueError(
                        section_name, key, section[key],
                        f"unset — this keyword is only valid on a '{allowed}' MCU section",
                    )
        if connection_raw == "io_board":
            self._check_io_board(section_name, section, "interface")
        can = self._parse_can(section_name, section, connection_raw)
        if _option_present(section, "SPI_freq") and _option_present(section, "SPI_clk_div"):
            raise InvalidValueError(
                section_name,
                "SPI_clk_div",
                section["SPI_clk_div"],
                "unset when SPI_freq is declared — the two set the same SPI clock "
                "(SPI_freq in Hz, SPI_clk_div as a Raspberry Pi 3/4 divider)",
            )
        sync_config = self._optional_bool(section, "sync_config")
        if sync_config is None and _option_present(section, "sync_config"):
            raise InvalidValueError(section_name, "sync_config", section["sync_config"], "true or false")
        return MCU(
            connection=connection_raw,
            interface=self._optional_string(section, "interface"),
            board=self._optional_string(section, "board"),
            baud_rate=self._optional_int(section_name, section, "baud_rate"),
            node_id=self._optional_int(section_name, section, "node_id"),
            parity=self._parse_parity(section_name, section),
            board_reset_pin=self._optional_string(section, "board_reset_pin"),
            spi_freq=self._optional_int(section_name, section, "SPI_freq"),
            spi_clk_div=self._optional_int(section_name, section, "SPI_clk_div"),
            pru_base_freq=self._optional_int(section_name, section, "PRU_base_freq"),
            step_rate=self._step_rate(section_name, section, connection_raw),
            spi_cs_pin=self._optional_string(section, "spi_cs_pin"),
            spi_cs_chip=self._optional_string(section, "spi_cs_chip"),
            reset_pin=self._optional_string(section, "reset_pin"),
            reset_chip=self._optional_string(section, "reset_chip"),
            sync_config=sync_config,
            chip=chip_for_board(self._optional_string(section, "board")) if connection_raw == "remora-spi" else None,
            **can,
        )

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _parse_io_board(self, section_name: str, section: configparser.SectionProxy) -> MCU:
        """``[io_board NAME]``: an MCU with ``connection: io_board`` implied
        and the USB serial device in ``serial`` (Klipper's key for a USB
        MCU), so the section reads like the board it describes."""
        self._check_io_board(section_name, section, "serial")
        return MCU(
            connection="io_board",
            interface=self._optional_string(section, "serial"),
            board=self._optional_string(section, "board"),
            baud_rate=self._optional_int(section_name, section, "baud_rate"),
        )

    # @intent:INT-0107 A slow USB IO node is an MCU driven by one userspace HAL component
    def _check_io_board(self, section_name: str, section: configparser.SectionProxy, device_key: str) -> None:
        """The serial device is required (the component opens exactly that
        port); the line speed, when given, is a positive integer."""
        if not self._optional_string(section, device_key):
            raise InvalidValueError(
                section_name, device_key, section.get(device_key, ""),
                "the board's USB serial device, best /dev/serial/by-id/...",
            )
        baud = self._optional_int(section_name, section, "baud_rate")
        if baud is not None and baud <= 0:
            raise InvalidValueError(section_name, "baud_rate", str(baud), "a positive line speed, e.g. 115200")

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _step_rate(self, section_name: str, section: configparser.SectionProxy, connection: str) -> int | None:
        """``step_rate``: the step rate (steps/s per motor) ``remora-spi``
        allows, apart from the firmware's base thread. Only for firmware
        that makes the steps on its step timer ("Step Generator":
        "Interrupt", up to 100 kHz per joint); the base thread itself keeps
        ``PRU_base_freq``."""
        rate = self._optional_int(section_name, section, "step_rate")
        if rate is None:
            return None
        if connection != "remora-spi":
            raise InvalidValueError(section_name, "step_rate", str(rate), "only on a remora-spi MCU")
        if not 10_000 <= rate <= 100_000:
            raise InvalidValueError(
                section_name, "step_rate", str(rate),
                "10000 to 100000 steps/s (the driver's lowest, the firmware step timer's highest)",
            )
        return rate

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_can(
        self,
        section_name: str,
        section: configparser.SectionProxy,
        connection: str,
    ) -> dict[str, Any]:
        """The CAN keys of a hub (``remora-spi``) or node (``remora-can``).

        Single-section checks only (UUID format, ranges); which hub a
        node belongs to and duplicate UUIDs / numbers are machine-wide —
        the validator's ``E_CAN_*`` rules.
        """
        if connection == "remora-spi":
            status_bit = self._optional_int(section_name, section, "can_status_bit")
            if status_bit is not None and not 0 <= status_bit <= 15:
                raise InvalidValueError(section_name, "can_status_bit", section["can_status_bit"], "an input bit 0 ... 15")
            return {
                "can_bitrate": self._optional_int(section_name, section, "can_bitrate"),
                "can_status_bit": status_bit,
            }
        if connection != "remora-can":
            return {}
        uuid = (self._optional_string(section, "canbus_uuid") or "").strip().lower()
        if not re.fullmatch(r"[0-9a-f]{12}", uuid):
            raise InvalidValueError(
                section_name, "canbus_uuid", section.get("canbus_uuid", ""),
                "the node's 12-hex-digit UUID (printed on the hub's debug console)",
            )
        node = self._optional_int(section_name, section, "can_node")
        if node is not None and not 1 <= node <= 15:
            raise InvalidValueError(section_name, "can_node", section["can_node"], "a node number 1 ... 15")
        mandatory = self._optional_bool(section, "mandatory")
        if mandatory is None and _option_present(section, "mandatory"):
            raise InvalidValueError(section_name, "mandatory", section["mandatory"], "true or false")
        return {
            "canbus_uuid": uuid,
            "can_node": node,
            "can_hub": self._optional_string(section, "can_hub"),
            "mandatory": mandatory,
        }

    # @intent:INT-0077 printer.cfg is parsed into a strict dataclass graph with actionable errors
    def _parse_parity(
        self,
        section_name: str,
        section: configparser.SectionProxy,
    ) -> str | None:
        """Normalise ``parity`` to vfdmod's ``none``/``even``/``odd``.

        Accepts the single-letter Modbus convention (``N``/``E``/``O``)
        case-insensitively so a datasheet value can be copied verbatim.
        """
        value = self._optional_string(section, "parity")
        if value is None:
            return None
        normalized = {"n": "none", "e": "even", "o": "odd"}.get(
            value.strip().lower(), value.strip().lower()
        )
        if normalized not in ("none", "even", "odd"):
            raise InvalidValueError(
                section_name, "parity", value, "one of 'none', 'even', 'odd' (or N/E/O)"
            )
        return normalized

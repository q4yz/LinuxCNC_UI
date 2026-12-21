"""Remora SPI MCU: base emission + pin routing.

`.agent/component/mcu_spi_remora.md` § 3 (base `loadrt`/E-stop chain/
`addf`) and § 4 (the pin router — endstops, plus `remora.SP.N`/
`remora.PV.N` for heater/fan/spindle analog channels).

The SPI link doubles as the watchdog (§ 3): `SPI-enable`/`SPI-reset`/
`SPI-status` are wired unconditionally in ``base_fragment``, the same
way :class:`ParportRouterMapper` always wires its own reset-time setup
— MCU-intrinsic, not something any request triggers.
"""

from __future__ import annotations

from typing import Any

from mappers.machineconfig import PinStringMapper, RemoraFirmwarePinMapper
from models.machineconfig.HardwareJsonModels import McuInfo
from models.machineconfig.HalFragmentModels import (
    RouterMcu,
    SERVO_THREAD,
    Addf,
    FirmwareModuleRequest,
    HalFragment,
    PinRequest,
    PinRole,
)

#: `chip: "lpc17xx"` loads the LPC-target component instead of the
#: default STM32 SPI one — `mcu_spi_remora.md` § 2's `computed.component`.
_LPC_CHIP = "lpc17xx"

#: ``temperature_sensors[].type`` -> ``(beta, r0 ohms, t0 degC)``.
#: "Generic 3950" is the standard NTC 100K B3950 curve Klipper/Marlin
#: ship as their own default — verified against the real, working
#: `machine_config/example/ender3/config.txt`'s `temp_extruder`/
#: `temp_bed` modules, not derived from generic thermistor tables.
#: Lookup is case-insensitive (`.cfg` authors capitalise inconsistently).
#: A `type` not listed here is an honest gap: no module is emitted
#: rather than guessing a curve that would silently misreport real
#: temperatures.
_THERMISTOR_CURVES: dict[str, tuple[int, int, int]] = {
    "generic 3950": (3950, 100000, 25),
}


#: Digital inputs / outputs per board — the SPI frame's 16-bit words
#: (`remora.input.NN` / `remora.output.NN`), shared with its CAN nodes.
_DIGITAL_BITS = 16


#: ``PinRequest.sensor_type`` of a ``temperature_mcu`` sensor: the
#: board's own MCU (die) temperature, on the next free ``remora.PV.N``
#: with the firmware's "MCU Temperature" module.
MCU_TEMP_SENSOR_TYPE = "temperature_mcu"
#: The SPI clock a failed ``remora-upload --sync`` is retried at (Hz):
#: uploads to a busy board got through at 1 MHz only.
SYNC_FALLBACK_HZ = 1_000_000
#: ``SPI_clk_div`` without ``spi_freq`` / ``spi_clk_div`` (bcm2835 divider).
DEFAULT_SPI_CLK_DIV = 64
#: Set points (``remora.SP.N``) per board, its CAN nodes included — the
#: firmware's ``VARIABLES`` (configuration.h).
REMORA_SET_POINTS = 6
#: Process variables (``remora.PV.N``) per board, its CAN nodes included.
REMORA_PROCESS_VARIABLES = 6
#: HAL signal of the probe latch's process variable (count * 4 + captures),
#: read by the machine backend (services.motion.ProbeLatch).
PROBE_LATCH_SIGNAL = "probe-latch"


class RemoraRouterMapper:
    """Routes :class:`PinRequest` entries whose ``pin.mcu_id`` is this MCU."""

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def thermistor_curve(sensor_type: str | None) -> tuple[int, int, int] | None:
        """``(beta, r0, t0)`` for a ``temperature_sensors[].type``, or
        ``None`` when no curve is known (see ``_THERMISTOR_CURVES``)."""
        return _THERMISTOR_CURVES.get(str(sensor_type or "").strip().lower())

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def base_fragment(target: RouterMcu) -> HalFragment:
        """§ 3 — component load, E-stop/SPI chain, thread attachment,
        plus the board's own `"Reset Pin"` firmware module when
        `board_reset_pin` is declared. MCU-intrinsic, same as the SPI-enable
        chain above it — not something any routed request triggers."""
        mcu: McuInfo = target.mcu
        if mcu.chip == _LPC_CHIP:
            loadrt = ["loadrt remora_lpc"]
        else:
            loadrt = ["loadrt remora-spi " + " ".join(RemoraRouterMapper._driver_params(mcu))]

        fragment = HalFragment(
            loadrt=loadrt,
            nets=[
                "net user-enable-out <= iocontrol.0.user-enable-out => remora.SPI-enable",
                "net user-request-enable <= iocontrol.0.user-request-enable => remora.SPI-reset",
                "net remora-status <= remora.SPI-status => iocontrol.0.emc-enable-in",
            ],
            addf=[
                Addf("remora.read", SERVO_THREAD, order=0),
                # last (tier 3): after every component that works on motion's
                # output in tier 2 (jointshape, the extruder component, the
                # CoreXY mixing) — tied in tier 2 they ran after the write and
                # the board got last period's positions.
                Addf("remora.update-freq", SERVO_THREAD, order=3),
                Addf("remora.write", SERVO_THREAD, order=3),
            ],
        )

        # Fault sources gating LinuxCNC's enable on top of the SPI link:
        # `[estop] fault_pin` read through this board (e.g. a relay
        # contact on the motor supply) and the CAN "Status Bit" (0 while
        # a mandatory node is missing — its `.not` twin is the fault).
        faults: list[str] = []
        if target.estop_fault:
            faults.append("estop-fault")
        can_status_bit = target.can_status_bit
        if can_status_bit is not None:
            faults.append("can-fault")
        # a heater's min / max temperature or thermal runaway (the heater
        # components' chain, HeaterHalMapper)
        if target.heater_fault:
            faults.append("heater-fault")
        if faults:
            # LinuxCNC may only run while the SPI link is up AND no fault
            # is present. `estop_latch` ANDs both (`ok-in` / `fault-in`)
            # and latches a dropout until the operator resets
            # (`user-request-enable`, the same edge that re-syncs the SPI
            # link). remora.read (order 0) sets SPI-status before the
            # latch (order 1) sees the reset; two faults are ORed first
            # (or2 also order 1, emitted before the latch: a stable sort).
            fragment.loadrt.append("loadrt estop_latch")
            # the faults ORed in a chain: estop-fault-or, estop-fault-or-2, ...
            ors = [("estop-fault-or" if k == 0 else f"estop-fault-or-{k + 1}") for k in range(len(faults) - 1)]
            if ors:
                fragment.loadrt.append(f"loadrt or2 names={','.join(ors)}")
                for name in ors:
                    fragment.addf.append(Addf(name, SERVO_THREAD, order=1))
            fragment.addf.append(Addf("estop-latch.0", SERVO_THREAD, order=1))
            fragment.nets = [
                "net user-enable-out <= iocontrol.0.user-enable-out => remora.SPI-enable",
                "net user-request-enable <= iocontrol.0.user-request-enable => remora.SPI-reset estop-latch.0.reset",
                "net remora-status <= remora.SPI-status => estop-latch.0.ok-in",
            ]
            if can_status_bit is not None:
                fragment.nets.append(f"net can-fault <= remora.input.{can_status_bit:02d}.not")
            if ors:
                fragment.nets += [f"net {faults[0]} => {ors[0]}.in0", f"net {faults[1]} => {ors[0]}.in1"]
                for k in range(1, len(ors)):
                    fragment.nets += [f"net estop-fault-or-out-{k} <= {ors[k - 1]}.out => {ors[k]}.in0",
                                      f"net {faults[k + 1]} => {ors[k]}.in1"]
                fragment.nets.append(f"net estop-fault-any <= {ors[-1]}.out => estop-latch.0.fault-in")
            else:
                fragment.nets.append(f"net {faults[0]} => estop-latch.0.fault-in")
            fragment.nets.append("net estop-ext <= estop-latch.0.ok-out => iocontrol.0.emc-enable-in")

        board_reset_pin = mcu.board_reset_pin
        if board_reset_pin:
            parsed = PinStringMapper.from_string(board_reset_pin)
            fragment.firmware_modules.append(
                FirmwareModuleRequest(
                    mcu_id=mcu.id,
                    module={
                        "Name": "reset_pin",
                        "Thread": "Servo",
                        "Type": "Reset Pin",
                        "Comment": "Reset pin",
                        "Pin": RemoraFirmwarePinMapper.to_firmware_pin(parsed.pin_id),
                    },
                )
            )

        return fragment

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def _driver_params(mcu: McuInfo) -> list[str]:
        """``loadrt remora-spi`` parameters for the declared host side.

        The SPI clock is ``SPI_freq`` (Hz — the generic spidev driver on
        the BTT CB1, the Pi 5 driver) or ``SPI_clk_div`` (the bcm2835
        divider on a Pi 3/4; the parser keeps them exclusive), with
        ``SPI_clk_div=64`` when neither is declared. ``reset_pin`` is a
        host GPIO here, not the board-side ``board_reset_pin``.
        """
        driver: list[str] = []
        # The driver's PRU_base_freq is only its step rate limit (it sends
        # the firmware frequencies in Hz): ``step_rate`` when the firmware
        # steps on its timer, else the base thread's own frequency.
        limit = getattr(mcu, "step_rate", None) or mcu.pru_base_freq
        if limit:
            driver.append(f"PRU_base_freq={limit}")
        if mcu.spi_freq:
            driver.append(f"SPI_freq={mcu.spi_freq}")
        else:
            driver.append(f"SPI_clk_div={mcu.spi_clk_div or DEFAULT_SPI_CLK_DIV}")
        for value, param in (
            (mcu.interface, "spi_dev"),
            (mcu.spi_cs_pin, "spi_cs_pin"),
            (mcu.spi_cs_chip, "spi_cs_chip"),
            (mcu.reset_pin, "reset_pin"),
            (mcu.reset_chip, "reset_chip"),
        ):
            if value:
                driver.append(f"{param}={value}")
        return driver

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def config_sync_line(mcu: McuInfo, config_file: str) -> str | None:
        """``loadusr -w remora-upload --sync ... config_<mcu>.txt``.

        Runs before ``loadrt remora-spi`` (the driver then owns the SPI
        link): the board compares the CRC-32 of the ``config.txt`` it
        booted with and only rewrites its SD card when it differs; with
        ``-w`` a failed sync stops LinuxCNC instead of running a board
        with a stale pin configuration. Same device, chip select and
        clock as the driver line. ``None`` for an LPC board (no SD
        upload) or ``sync_config: false`` (firmware without it).

        Above :data:`SYNC_FALLBACK_HZ` a sync that fails (a busy board
        does not answer at the driver's clock) is tried once more at that
        clock. ``loadusr`` runs one program and halcmd hands quotes on
        literally (``sh -c "a || b"`` looks for a program named
        ``"a || b"``), so the retry is a small script written next to the
        config (:meth:`config_sync_script`) and run as ``sh <script>``.
        """
        if mcu.chip == _LPC_CHIP or mcu.sync_config is False:
            return None
        script = RemoraRouterMapper.config_sync_script(mcu, config_file)
        if script is not None:
            return f"loadusr -w sh {RemoraRouterMapper.sync_script_name(config_file)}"
        args = RemoraRouterMapper.link_args(mcu)
        return f"loadusr -w {' '.join(['remora-upload', '--sync', *args, config_file])}"

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def sync_script_name(config_file: str) -> str:
        """``config_mcu.txt`` -> ``sync_config_mcu.sh``."""
        stem = config_file[:-4] if config_file.endswith(".txt") else config_file
        return f"sync_{stem}.sh"

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def config_sync_script(mcu: McuInfo, config_file: str) -> str | None:
        """The sync with its retry at :data:`SYNC_FALLBACK_HZ`, as a shell
        script — ``None`` when the link already runs at or below it (one
        plain ``remora-upload`` line, no script)."""
        if (mcu.spi_freq or 0) <= SYNC_FALLBACK_HZ:
            return None
        command = " ".join(["remora-upload", "--sync", *RemoraRouterMapper.link_args(mcu), config_file])
        slow_args = RemoraRouterMapper.link_args(mcu.model_copy(update={"spi_freq": None})) + ["-s", str(SYNC_FALLBACK_HZ)]
        slow = " ".join(["remora-upload", "--sync", *slow_args, config_file])
        return (
            "#!/bin/sh\n"
            "# Generated: sync the board's config.txt; retry at a slower SPI clock\n"
            "# when the board does not answer at the driver's.\n"
            f"{command} && exit 0\n"
            f"echo \"remora-upload: sync failed at the driver's clock, retrying at {SYNC_FALLBACK_HZ} Hz\" >&2\n"
            f"exec {slow}\n"
        )

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def link_args(mcu: McuInfo) -> list[str]:
        """``remora-upload`` options for the link the driver line uses —
        spidev, GPIO chip select and SPI clock. Shared by the HAL sync
        line and the manual upload (``RemoraBoardUploader``)."""
        args: list[str] = []
        if mcu.interface:
            args += ["-d", mcu.interface]
        if mcu.spi_cs_pin:
            args += ["--spi-cs-pin", mcu.spi_cs_pin]
        if mcu.spi_cs_chip:
            args += ["--spi-cs-chip", mcu.spi_cs_chip]
        if mcu.spi_freq:
            args += ["-s", str(mcu.spi_freq)]
        return args

    # @intent:INT-0076 Pin requests are routed in a second pass by the MCU's own router
    @staticmethod
    def route(requests: list[PinRequest], reserved_input: int | None = None) -> HalFragment:
        """§ 4 — digital inputs (endstops, E-stop `fault_pin`, ...) +
        analog SP/PV channels.

        Each role *group* gets its **own** index counter. Sharing one
        `enumerate()` index across roles would leave gaps the moment a
        machine mixes endstops with heaters (ender3 does exactly
        this) — request 3 being an ``ANALOG_OUT`` must not burn
        `remora.input.03` that request 4's endstop then never gets.
        ``ENDSTOP`` and ``DIGITAL_IN`` share one counter/bit-space on
        purpose: both land on the same `remora.input.NN` array and the
        same firmware "Digital Pin"/``Mode: Input`` module shape — the
        *only* difference is the firmware module's ``Name`` (kept
        distinct so `config.txt` never calls an E-stop input pin
        "endstop_..."), not the routing itself.

        ``DIGITAL_OUT`` has its own bit-space: `remora.output.NN` and a
        "Digital Pin" with ``Mode: Output`` — the shape of the Remora-m8p
        fork's verified sample (`Firmware/ConfigSamples/BTT_EBB42`). Its
        ``Safe State`` — the *physical* level while LinuxCNC is
        disconnected (the firmware does not apply ``Invert`` to it) — is
        always Low, inverted pin or not: the machine must be safe at Low. Inversion is the module's ``Invert`` key here — outputs have
        no HAL-side `.not` twin.
        """
        fragment = HalFragment()
        # The CAN "Status Bit" (``reserved_input``) is a hub input bit
        # too — the firmware owns it, so no Digital Pin may take it.
        inputs = (bit for bit in range(_DIGITAL_BITS) if bit != reserved_input)
        digital_out_index = 0
        sp_index = 0
        pv_index = 0
        chains: dict[str, dict[str, Any]] = {}
        for request in requests:
            if request.role in (PinRole.ENDSTOP, PinRole.DIGITAL_IN):
                bit = next(inputs, None)
                if bit is None:
                    raise ValueError(
                        f"{request.owner}: more than {_DIGITAL_BITS - (reserved_input is not None)} digital "
                        "inputs on one Remora board (its nodes included)"
                    )
                nn = f"{bit:02d}"
                # Writer only — the component mapper already emitted the
                # reader side (`net <signal> => joint.N....`) as a separate
                # `net` line; HAL lets the same net name accumulate pins
                # across statements, matching the reference file's split.
                # The firmware's ``Pin`` string is the bare pin: no
                # Klipper `^` / `~` / `!` prefix. Its STM32 pin parser
                # rejects a prefixed name, the module then runs on an
                # unconfigured pin and the board hard faults at start
                # (a boot loop, no SPI upload possible). Pull-up /
                # pull-down are the module's ``Modifier`` key.
                # Inversion happens HAL-side instead: the Remora driver
                # exports an inverted twin `remora.input.NN.not` next
                # to every `remora.input.NN` (same idea as parport's
                # `-in-not`), so `!PG6` reads the `.not` pin.
                suffix = ".not" if request.pin.invert else ""
                fragment.nets.append(f"net {request.signal} remora.input.{nn}{suffix}")
                name_prefix = "endstop" if request.role is PinRole.ENDSTOP else "digital_in"
                input_module: dict[str, object] = {
                    "Name": f"{name_prefix}_{request.owner}",
                    "Thread": "Servo",
                    # "Digital Pin" (with the space) — the real
                    # reference config.txt's literal key; not a
                    # guess (machine_config/example/ender3/config.txt).
                    "Type": "Digital Pin",
                    "Comment": request.owner,
                    "Pin": RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id),
                    "Mode": "Input",
                    "Data Bit": bit,
                }
                if request.pin.pullup:
                    input_module["Modifier"] = "Pull Up"
                elif request.pin.pulldown:
                    input_module["Modifier"] = "Pull Down"
                fragment.firmware_modules.append(
                    FirmwareModuleRequest(mcu_id=request.pin.mcu_id, module=input_module)
                )
                if request.latch_joint is not None:
                    # The touch probe, on Z's board: the exact Z step count at its
                    # trigger edge (Remora-m8p modules/probeLatch), on the next PV.
                    fragment.nets.append(f"net {PROBE_LATCH_SIGNAL} <= remora.PV.{pv_index}")
                    latch_module: dict[str, object] = {
                        "Name": "probe_latch",
                        "Thread": "Base",
                        "Type": "Probe Latch",
                        "Comment": request.owner,
                        "Pin": input_module["Pin"],
                        "Joint Number": request.latch_joint,
                        "PV[i]": pv_index,
                        "Invert": "True" if request.pin.invert else "False",
                    }
                    if "Modifier" in input_module:
                        latch_module["Modifier"] = input_module["Modifier"]
                    fragment.firmware_modules.append(
                        FirmwareModuleRequest(mcu_id=request.pin.mcu_id, module=latch_module)
                    )
                    pv_index += 1
            elif request.role is PinRole.DIGITAL_OUT:
                if digital_out_index >= _DIGITAL_BITS:
                    raise ValueError(
                        f"{request.owner}: more than {_DIGITAL_BITS} digital outputs on one Remora board "
                        "(its nodes included)"
                    )
                nn = f"{digital_out_index:02d}"
                fragment.nets.append(f"net {request.signal} => remora.output.{nn}")
                module: dict[str, object] = {
                    "Name": f"digital_out_{request.owner}",
                    "Thread": "Servo",
                    "Type": "Digital Pin",
                    "Comment": request.owner,
                    "Pin": RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id),
                    "Mode": "Output",
                    "Data Bit": digital_out_index,
                    "Safe State": "Low",
                }
                if request.pin.invert:
                    module["Invert"] = "True"
                fragment.firmware_modules.append(
                    FirmwareModuleRequest(mcu_id=request.pin.mcu_id, module=module)
                )
                digital_out_index += 1
            elif request.role is PinRole.ANALOG_OUT:
                fragment.nets.append(f"net {request.signal} => remora.SP.{sp_index}")
                firmware_pin = RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id)
                fragment.firmware_modules.append(
                    FirmwareModuleRequest(
                        mcu_id=request.pin.mcu_id,
                        module={
                            "Name": f"pwm_{request.owner}",
                            "Thread": "Servo",
                            "Type": "PWM",
                            "Comment": request.owner,
                            "SP[i]": sp_index,
                            "PWM Pin": firmware_pin,
                        },
                    )
                )
                sp_index += 1
            elif request.role is PinRole.RGB and request.led is not None:
                # One set point per segment, 0xRRGGBB; the chain is one
                # "RGB" module (Remora-m8p modules/rgb), built below.
                fragment.nets.append(f"net {request.signal} => remora.SP.{sp_index}")
                chain_count, order, first, count = request.led
                chain = chains.setdefault(request.owner, {
                    "mcu_id": request.pin.mcu_id,
                    "module": {
                        "Name": f"rgb_{request.owner}",
                        "Thread": "Servo",
                        "Type": "RGB",
                        "Comment": request.owner,
                        "Pin": RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id),
                        "Chain Count": chain_count,
                        "Color Order": order,
                        "Segments": [],
                    },
                })
                chain["module"]["Segments"].append({"First": first, "Count": count, "SP[i]": sp_index})
                sp_index += 1
            elif request.role is PinRole.ACCEL and request.accel is not None:
                # A CAN node's ADXL345 (Remora-m8p CAN_PROTOCOL.md): the
                # node reads it, the hub writes X / Y (mm/s²) into two PVs.
                axes_map, rate, sck, mosi, miso = request.accel
                accel_module: dict[str, Any] = {
                    "Type": "ADXL345",
                    "Comment": request.owner,
                    "CS Pin": RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id),
                }
                for key, raw in (("SCK Pin", sck), ("MOSI Pin", mosi), ("MISO Pin", miso)):
                    if raw:
                        accel_module[key] = RemoraFirmwarePinMapper.to_firmware_pin(raw)
                for axis in ("x", "y"):
                    fragment.nets.append(f"net {request.signal}-{axis} <= remora.PV.{pv_index}")
                    accel_module[f"{axis.upper()} PV[i]"] = pv_index
                    pv_index += 1
                accel_module.update({"Axes Map": axes_map, "Range": 16, "Rate": rate})
                fragment.firmware_modules.append(FirmwareModuleRequest(mcu_id=request.pin.mcu_id, module=accel_module))
            elif request.role is PinRole.ANALOG_IN and request.sensor_type == MCU_TEMP_SENSOR_TYPE:
                # The board's own die temperature ("MCU Temperature"
                # module, Remora-m8p modules/mcuTemp) on the next free PV.
                fragment.nets.append(f"net {request.signal} <= remora.PV.{pv_index}")
                fragment.firmware_modules.append(
                    FirmwareModuleRequest(
                        mcu_id=request.pin.mcu_id,
                        module={
                            "Name": "mcu_temp",
                            "Thread": "Servo",
                            "Type": "MCU Temperature",
                            "Comment": request.owner,
                            "PV[i]": pv_index,
                        },
                    )
                )
                pv_index += 1
            elif request.role is PinRole.ANALOG_IN and request.analog_in is not None:
                scale, offset, update_hz = request.analog_in
                fragment.nets.append(f"net {request.signal} <= remora.PV.{pv_index}")
                analog_module: dict[str, object] = {
                    "Name": f"analog_in_{request.owner}",
                    "Thread": "Servo",
                    "Type": "Analog In",
                    "Comment": request.owner,
                    "Pin": RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id),
                    "PV[i]": pv_index,
                    "Update Hz": update_hz,
                }
                if scale != 1.0:
                    analog_module["Scale"] = scale
                if offset != 0.0:
                    analog_module["Offset"] = offset
                fragment.firmware_modules.append(
                    FirmwareModuleRequest(mcu_id=request.pin.mcu_id, module=analog_module)
                )
                pv_index += 1
            elif request.role is PinRole.ANALOG_IN:
                fragment.nets.append(f"net {request.signal} <= remora.PV.{pv_index}")
                curve = RemoraRouterMapper.thermistor_curve(request.sensor_type)
                if curve is not None:
                    beta, r0, t0 = curve
                    firmware_pin = RemoraFirmwarePinMapper.to_firmware_pin(request.pin.pin_id)
                    fragment.firmware_modules.append(
                        FirmwareModuleRequest(
                            mcu_id=request.pin.mcu_id,
                            module={
                                "Name": f"temp_{request.owner}",
                                "Thread": "Servo",
                                "Type": "Temperature",
                                "Comment": request.owner,
                                "PV[i]": pv_index,
                                "Sensor": "Thermistor",
                                "Thermistor": {
                                    "Pin": firmware_pin,
                                    "beta": beta,
                                    "r0": r0,
                                    "t0": t0,
                                },
                            },
                        )
                    )
                # An unrecognised (or absent) sensor type stays an
                # honest gap — no module, since a fabricated curve
                # would silently misreport real temperatures. The HAL
                # `net` line above is still emitted either way.
                pv_index += 1
        for chain in chains.values():
            fragment.firmware_modules.append(
                FirmwareModuleRequest(mcu_id=chain["mcu_id"], module=chain["module"])
            )
        if pv_index > REMORA_PROCESS_VARIABLES:
            raise ValueError(
                f"{pv_index} process variables (temperatures, the MCU temperature, an accelerometer's X / Y) "
                f"on one Remora board, its nodes included; it has {REMORA_PROCESS_VARIABLES} (firmware VARIABLES)"
            )
        if sp_index > REMORA_SET_POINTS:
            raise ValueError(
                f"{sp_index} set points (heaters, fans, PWM outputs, LED segments) on one Remora "
                f"board, its nodes included; it has {REMORA_SET_POINTS} (firmware VARIABLES)"
            )
        return fragment


__all__ = ["MCU_TEMP_SENSOR_TYPE", "PROBE_LATCH_SIGNAL", "REMORA_PROCESS_VARIABLES", "REMORA_SET_POINTS", "RemoraRouterMapper"]

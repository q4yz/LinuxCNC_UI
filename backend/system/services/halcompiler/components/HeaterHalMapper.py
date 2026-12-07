"""One heater/heated_bed/extruder tool's thermal half -> :class:`HalFragment`
(`.agent/component/heater.md` § 3, `exturder.md` § 3's "thermal half").

Covers both `[extruder]` and `[heater_bed]`-shaped tools identically —
`exturder.md` says as much ("the thermal half is heater.md verbatim
and is not repeated here"). The extruder's *motion* half (the joint
and its axis) is already handled by `StepperHalMapper`/
`RemoraStepperHalMapper`; this mapper only ever emits the PID/watermark
loop, the sensor reading, and (if the tool references one) a passthrough
export for its cooling fan — never step/dir/enable.

Grounded in `machine_config/example/ender3/3Dprinter.hal`'s real bed
and extruder-0 `PIDcontroller` sections, including the `.auto` wiring
off `remora-status` — the link-health watchdog that holds the loop in
manual until the board answers, so a dead MCU can't leave the heater
output latched. That signal only exists because `RemoraRouterMapper`
emits it unconditionally; heater support is Remora-only for now (the
same class-A gap `heater.md` § 4 already documents — no ADC on a bare
parallel port, `E_NO_ANALOG_INPUT`).
"""

from __future__ import annotations

from mappers.machineconfig import PinStringMapper, heater_ini_section
from models.machineconfig.HardwareJsonModels import Fan, TemperatureSensor, Tool
from models.machineconfig.HalFragmentModels import (
    SERVO_THREAD,
    Addf,
    HalFragment,
    PinRequest,
    PinRole,
)

#: `comp` (watermark) hysteresis default — `heater.md` § 1's documented
#: default. Not yet a `Tool` field, so every watermark heater gets it
#: for now.
_DEFAULT_HYSTERESIS = 2.0
#: `max_temp` when the profile has none (Klipper requires one): the
#: heater component's range check still runs.
DEFAULT_MAX_TEMP = {"extruder": 300.0, "heated_bed": 130.0}
#: `min_temp` when the profile has none: an open thermistor reads below.
DEFAULT_MIN_TEMP = 5.0
#: Klipper's verify_heater `check_gain_time`: a bed heats slower.
CHECK_GAIN_TIME = {"extruder": 20.0, "heated_bed": 60.0}
#: The heater faults' chain end: the Remora router puts it on the E-stop latch.
HEATER_FAULT = "heater-fault"

#: Duty-cycle ceiling the bit->float `scale` stage maps "on" to —
#: `heater.md` § 1's documented default, matching the PID branch's own
#: `CVmax` convention (0-100 %, not 0.0-1.0) so both control modes
#: feed `remora.SP.N` the same units.
_DEFAULT_MAX_POWER = 100.0


class HeaterHalMapper:
    """PID or watermark control loop, sensor reading, optional fan export."""

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def component(heater_id: str) -> str:
        """The heater's ``heater`` safety component instance."""
        return f"heater-{heater_id}"

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def guarded(heater: Tool, sensor: TemperatureSensor | None) -> bool:
        """The heater gets the ``heater`` component (it needs a sensor)."""
        return sensor is not None

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def to_fragment(
        heater: Tool,
        sensor: TemperatureSensor | None,
        fan: Fan | None,
        fault_in: str | None = None,
        fault_out: str = HEATER_FAULT,
    ) -> HalFragment:
        """``fault_in`` / ``fault_out``: the heater faults' chain — the
        previous heater's signal and this one's (the last one's is
        :data:`HEATER_FAULT`, the E-stop latch's fault input)."""
        fragment = HalFragment()
        heater_id = heater.id
        sensor_id = sensor.id if sensor else None

        if HeaterHalMapper.guarded(heater, sensor):
            assert sensor_id is not None
            HeaterHalMapper._safety(fragment, heater, heater_id, sensor_id, fault_in, fault_out)
            loop_out = f"{heater_id}-loop-CV"
        else:
            HeaterHalMapper._heat_ok(fragment, heater_id)
            loop_out = f"{heater_id}-heater-SP"
        if HeaterHalMapper.control(heater) == "watermark":
            HeaterHalMapper._watermark_loop(fragment, heater, heater_id, sensor_id, loop_out)
        else:
            HeaterHalMapper._pid_loop(fragment, heater_id, sensor_id, loop_out)

        HeaterHalMapper._request(fragment, heater.heater_pin, f"{heater_id}-heater-SP", PinRole.ANALOG_OUT, heater_id)
        if sensor is not None:
            HeaterHalMapper._request(
                fragment, sensor.pin, f"{sensor_id}-PV", PinRole.ANALOG_IN, sensor.id, sensor_type=sensor.type
            )

        fan_ref = heater.fan
        if fan_ref and fan is not None:
            # Passthrough only — matches the reference machine, which
            # wires a referenced fan as a plain SP channel with no
            # temperature gating (`ext0-cooling-SP => remora.SP.2`,
            # nothing more). `fan.md`'s richer `kind: heater` wcomp
            # gating needs schema fields `fans[]` doesn't carry yet
            # (that file's own § 2 admission) — future work, not a
            # regression from what ender3 actually does today.
            HeaterHalMapper._request(fragment, fan.pin, f"{fan_ref}-SP", PinRole.ANALOG_OUT, heater_id)

        return fragment

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def control(heater: Tool) -> str:
        """``pid`` (Klipper's default) or ``watermark``."""
        return (heater.control or "pid").strip().lower()

    # -- E-stop, min / max temperature, thermal runaway ------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _safety(
        fragment: HalFragment,
        heater: Tool,
        heater_id: str,
        sensor_id: str,
        fault_in: str | None,
        fault_out: str,
    ) -> None:
        """The ``heater`` component (Remora-m8p `LinuxCNC/Components/Heater/
        heater.comp`) between the loop and the board's output: heats only
        while the board answers (``remora-status``), the machine is out of
        E-stop (``user-enable-out``) and there is no fault — a temperature
        outside ``[min_temp, max_temp]`` (an open / shorted thermistor) or
        a thermal runaway (Klipper's verify_heater: the temperature falls
        away from the target, or does not rise while heating up). A fault
        cuts the output in realtime and goes through the chain of all
        heaters to the E-stop latch (``heater-fault``)."""
        comp = HeaterHalMapper.component(heater_id)
        kind = heater.type or "extruder"
        min_temp = DEFAULT_MIN_TEMP if heater.min_temp is None else heater.min_temp
        max_temp = heater.max_temp if heater.max_temp else DEFAULT_MAX_TEMP.get(kind, 300.0)
        max_power = _DEFAULT_MAX_POWER * (1.0 if heater.max_power is None else heater.max_power)
        fragment.loadrt.append(f"loadrt heater names={comp}")
        # after the loops (order 1): this period's output, gated
        fragment.addf.append(Addf(comp, SERVO_THREAD, order=2))
        fragment.setp.extend([
            f"setp {comp}.min-temp {min_temp:g}",
            f"setp {comp}.max-temp {max_temp:g}",
            f"setp {comp}.max-cv {max_power:g}",
            f"setp {comp}.check-gain-time {CHECK_GAIN_TIME.get(kind, 20.0):g}",
        ])
        fragment.nets.extend([
            f"net remora-status => {comp}.link-ok",
            f"net user-enable-out => {comp}.enable",
            f"net {sensor_id}-PV => {comp}.pv",
            f"net {heater_id}-SP => {comp}.sp",
            f"net {heater_id}-heat-ok <= {comp}.heat-ok",
            f"net {heater_id}-loop-CV => {comp}.cv-in",
            f"net {heater_id}-heater-SP <= {comp}.cv-out",
        ])
        if fault_in:
            fragment.nets.append(f"net {fault_in} => {comp}.fault-in")
        fragment.nets.append(f"net {fault_out} <= {comp}.fault-out")

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _heat_ok(fragment: HalFragment, heater_id: str) -> None:
        """No sensor (no ``heater`` component): ``<id>-heat-ok`` = the board
        answers AND the machine is out of E-stop."""
        gate = f"heat-ok-{heater_id}"
        fragment.loadrt.append(f"loadrt and2 names={gate}")
        fragment.addf.append(Addf(gate, SERVO_THREAD, order=1))
        fragment.nets.extend(
            [
                f"net remora-status => {gate}.in0",
                f"net user-enable-out => {gate}.in1",
                f"net {heater_id}-heat-ok <= {gate}.out",
            ]
        )

    # -- control loops ----------------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _pid_loop(fragment: HalFragment, heater_id: str, sensor_id: str | None, loop_out: str) -> None:
        section = heater_ini_section(heater_id)
        pid = f"PID-{heater_id}"

        fragment.loadrt.append(f"loadrt PIDcontroller names={pid}")
        fragment.addf.append(Addf(f"{pid}.compute", SERVO_THREAD, order=1))

        # Manual mode outputs 0 (PIDcontroller), so no link or an E-stop = off.
        fragment.nets.append(f"net {heater_id}-heat-ok => {pid}.auto")
        fragment.nets.append(f"net {heater_id}-SP => {pid}.SP")
        if sensor_id is not None:
            fragment.nets.append(f"net {sensor_id}-PV => {pid}.PV")
        # PID_CALIBRATE: `tune-<id>` hands the output to the UI's relay
        # duty while webgui.tune-<id>-enable AND heat-ok hold (E-stop = off).
        mux, gate = f"tune-{heater_id}", f"tune-ok-{heater_id}"
        fragment.loadrt.extend([f"loadrt mux2 names={mux}", f"loadrt and2 names={gate}"])
        fragment.addf.extend([Addf(gate, SERVO_THREAD, order=1), Addf(mux, SERVO_THREAD, order=1)])
        fragment.nets.append(f"net {heater_id}-pid-CV {pid}.CV => {mux}.in0")
        fragment.nets.append(f"net {heater_id}-heat-ok => {gate}.in1")
        fragment.nets.append(f"net {heater_id}-tune {gate}.out => {mux}.sel")
        fragment.nets.append(f"net {loop_out} <= {mux}.out")

        fragment.setp.extend(
            [
                f"setp {pid}.pOnM [{section}]PID_PONM",
                f"setp {pid}.direction [{section}]PID_DIR",
                f"setp {pid}.KP [{section}]PID_KP",
                f"setp {pid}.KI [{section}]PID_KI",
                f"setp {pid}.KD [{section}]PID_KD",
                f"setp {pid}.SPmin [{section}]PID_SPMIN",
                f"setp {pid}.SPmax [{section}]PID_SPMAX",
                f"setp {pid}.CVmin [{section}]PID_CVMIN",
                f"setp {pid}.CVmax [{section}]PID_CVMAX",
            ]
        )

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _watermark_loop(
        fragment: HalFragment, heater: Tool, heater_id: str, sensor_id: str | None, loop_out: str
    ) -> None:
        """`comp` alone is not enough here: its `.out` is a HAL **bit**
        (on/off), but `<id>-heater-SP` is routed straight into
        `remora.SP.N` — a **float** duty-cycle channel, the same one
        the PID loop's float `.CV` output feeds. Linking a bit pin to
        a float pin is a HAL type error at load, not a runtime one —
        caught before it ever reached real hardware, but a real bug in
        what was emitted. Fixed with `conv_bit_float` (the exact
        bit->float idiom `fan.md`'s own `kind: heater` gating already
        uses) then a `scale` stage so "on" reads as `max_power` percent
        rather than `1.0`, matching the PID branch's CVmax convention.
        """
        comp = f"comp-{heater_id}"
        gate = f"heat-gate-{heater_id}"
        conv = f"conv-{heater_id}"
        duty = f"duty-{heater_id}"
        # hardware.json has no hysteresis (Klipper's max_delta) yet: the default.
        hysteresis = _DEFAULT_HYSTERESIS
        # Klipper's max_power is 0.0-1.0 (None: 1.0); the duty channel is 0-100 %.
        max_power = _DEFAULT_MAX_POWER * (1.0 if heater.max_power is None else heater.max_power)

        fragment.loadrt.extend(
            [
                f"loadrt comp names={comp}",
                f"loadrt and2 names={gate}",
                f"loadrt conv_bit_float names={conv}",
                f"loadrt scale names={duty}",
            ]
        )
        fragment.addf.extend(
            [
                Addf(comp, SERVO_THREAD, order=1),
                Addf(gate, SERVO_THREAD, order=1),
                Addf(conv, SERVO_THREAD, order=1),
                Addf(duty, SERVO_THREAD, order=1),
            ]
        )
        fragment.setp.extend([f"setp {comp}.hyst {hysteresis}", f"setp {duty}.gain {max_power}"])

        if sensor_id is not None:
            fragment.nets.append(f"net {sensor_id}-PV => {comp}.in0")
        fragment.nets.append(f"net {heater_id}-SP => {comp}.in1")
        # Heat only while the comparator asks for it AND `<id>-heat-ok` holds.
        fragment.nets.append(f"net {heater_id}-heat-bit {comp}.out => {gate}.in0")
        fragment.nets.append(f"net {heater_id}-heat-ok => {gate}.in1")
        fragment.nets.append(f"net {heater_id}-heat-on {gate}.out => {conv}.in")
        fragment.nets.append(f"net {heater_id}-heat-frac {conv}.out => {duty}.in")
        fragment.nets.append(f"net {loop_out} <= {duty}.out")

    # -- shared -------------------------------------------------------------- #

    # @intent:INT-0075 Each component maps to a HalFragment; its realtime and UI halves are separate mappers
    @staticmethod
    def _request(
        fragment: HalFragment,
        raw: str | None,
        signal: str,
        role: PinRole,
        owner: str,
        sensor_type: str | None = None,
    ) -> None:
        if not raw:
            return
        fragment.requests.append(
            PinRequest(
                signal=signal,
                role=role,
                pin=PinStringMapper.from_string(raw),
                owner=owner,
                sensor_type=sensor_type,
            )
        )


__all__ = ["HEATER_FAULT", "HeaterHalMapper"]

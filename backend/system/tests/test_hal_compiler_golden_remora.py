"""End-to-end compile, checked against a real, working class-B machine.

`machine_config/example/ender3/ender3.hal` + `3Dprinter.hal` are a
hand-written, functional Remora SPI (class B) config — a real Ender 3
running an SKR v1.4 board via Remora. This fixture mirrors its joint
layout (read directly off those files) as `hardware.json`, compiles
it, and checks the output is *structurally* equivalent — same
components loaded, same `addf` order, same net-graph shape — not a
byte-for-byte diff.

Two deliberate differences from the reference text. First, the real
file also wires every endstop into `joint.N.neg-lim-sw-in`; this
compiler wires `home-sw-in` only — a switch already pressed at
start-up would otherwise read as a tripped limit and fault the machine
before homing. Second, the real file writes one combined `net X-stop
remora.input.00 => ...` line. This compiler instead
splits writer and reader across two `net <signal> ...` statements —
the same split Phase 1 already uses for parport endstops (the
component mapper emits the reader, the router emits the writer). HAL
lets a net name accumulate targets across statements, so the result is
functionally identical; only the split is new relative to the source
text, not the wiring itself.

Facts asserted here are quoted from those files, not invented:

  * 4 joints: X(0), Y(1), Z(2), extruder/A(3) — `ender3.hal` "joint N setup"
  * no joint has `steplen`/`stepspace`/`dirhold`/`dirsetup` — Remora owns pulses
  * `remora.joint.N.enable` is wired for every joint, unconditionally
  * addf order: `remora.read` -> motion-command-handler ->
    motion-controller -> `remora.update-freq` -> `remora.write`,
    all servo-thread, no base-thread functions at all
  * `3Dprinter.hal`: only X/Y/Z (joints 0-2) have an endstop; the
    extruder (joint 3) has none
  * each wired endstop targets `home-sw-in` only (see above)
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from services.halcompiler import compile_machine_hal, validate_machine
from services.halcompiler.HalAssembler import HalAssembler
from tests.hal_wires import wires

REPO_ROOT = Path(__file__).resolve().parents[3]
REFERENCE_HAL = REPO_ROOT / "machine_config" / "example" / "ender3" / "ender3.hal"
REFERENCE_ENDSTOPS = REPO_ROOT / "machine_config" / "example" / "ender3" / "3Dprinter.hal"
REFERENCE_CONFIG = REPO_ROOT / "machine_config" / "example" / "ender3" / "config.txt"

PAYLOAD: dict[str, Any] = {
    "version": "2.2",
    "machine": "ender3_reference",
    "source": "test",
    "kinematics": "cartesian",
    "hal_type": "remora",
    "mcus": [
        {
            "id": "mcu",
            "connection": "remora-spi",
            "board": "BIGTREETECH OCTOPUS",
            "board_reset_pin": "PC15",
            "spi_clk_div": 64,
        }
    ],
    "axes": [
        {"id": "x", "joint_numbers": [0], "endstop": "endstop_x"},
        {"id": "y", "joint_numbers": [1], "endstop": "endstop_y"},
        {"id": "z", "joint_numbers": [2], "endstop": "endstop_z"},
        {"id": "a", "joint_numbers": [3]},
    ],
    "joints": [
        {"id": "stepper_x", "joint_number": 0, "step_pin": "mcu:PF13", "dir_pin": "mcu:PF12", "enable_pin": "mcu:PF14"},
        {"id": "stepper_y", "joint_number": 1, "step_pin": "mcu:PG0", "dir_pin": "mcu:PG1", "enable_pin": "mcu:PF15"},
        {"id": "stepper_z", "joint_number": 2, "step_pin": "mcu:PF11", "dir_pin": "mcu:PG3", "enable_pin": "mcu:PG5"},
        {"id": "extruder", "joint_number": 3, "step_pin": "mcu:PF9", "dir_pin": "mcu:PF10", "enable_pin": "mcu:PG2"},
    ],
    "drivers": [],
    "fans": [{"id": "fan_heater_extruder", "pin": "mcu:PB1"}],
    "temperature_sensors": [
        {"id": "bed", "pin": "mcu:PA0", "type": "Generic 3950"},
        {"id": "extruder", "pin": "mcu:PA1", "type": "Generic 3950"},
    ],
    "tools": [
        {
            "id": "heater_bed",
            "type": "heated_bed",
            "sensor": "bed",
            "heater_pin": "mcu:PB7",
            "control": "pid",
            "min_temp": 0.0,
            "max_temp": 130.0,
        },
        {
            "id": "heater_extruder",
            "type": "extruder",
            "sensor": "extruder",
            "heater_pin": "mcu:PE3",
            "fan": "fan_heater_extruder",
            "control": "pid",
            "min_temp": 0.0,
            "max_temp": 250.0,
        },
    ],
    "endstops": [
        {"id": "endstop_x", "pin": "mcu:PC0"},
        {"id": "endstop_y", "pin": "mcu:PC1"},
        {"id": "endstop_z", "pin": "mcu:PC2"},
    ],
}


@pytest.fixture()
def fragment():
    return HalAssembler(PAYLOAD).assemble()


def test_reference_files_exist():
    assert REFERENCE_HAL.exists(), f"reference machine missing: {REFERENCE_HAL}"
    assert REFERENCE_ENDSTOPS.exists(), f"reference machine missing: {REFERENCE_ENDSTOPS}"
    assert REFERENCE_CONFIG.exists(), f"reference machine missing: {REFERENCE_CONFIG}"


def test_fixture_validates_clean():
    assert validate_machine(PAYLOAD) == []


def test_component_set_matches_the_reference_machine():
    fragment = HalAssembler(PAYLOAD).assemble()
    reference = REFERENCE_HAL.read_text(encoding="utf-8")

    for loadrt_component in ("KINEMATICS", "EMCMOT", "remora-spi"):
        assert any(loadrt_component in line for line in fragment.loadrt), loadrt_component
        assert loadrt_component in reference, f"test fixture drifted from {loadrt_component}"

    # Class B: never a stepgen.
    assert not any("stepgen" in line for line in fragment.loadrt)
    assert "stepgen" not in reference


def test_addf_is_all_servo_thread_no_base_thread_at_all():
    fragment = HalAssembler(PAYLOAD).assemble()
    assert not any(a.thread == "base-thread" for a in fragment.addf)

    # Order=1 tier: motion-command-handler/motion-controller (the
    # `motion` fragment, always first into `combine()`), the E-stop latch
    # (the heaters' faults gate the enable), each heater's PID compute
    # (declared bed-before-extruder); order 2: each heater's safety
    # component (gates this period's loop output) — before `remora.write`.
    servo = [a.func for a in sorted(fragment.addf, key=lambda a: a.order)]
    assert servo == [
        "remora.read",
        "motion-command-handler",
        "motion-controller",
        "estop-latch.0",
        "PID-heater_bed.compute",
        "tune-ok-heater_bed",
        "tune-heater_bed",
        "PID-heater_extruder.compute",
        "tune-ok-heater_extruder",
        "tune-heater_extruder",
        "heater-heater_bed",  # min / max temperature, thermal runaway
        "heater-heater_extruder",
        "remora.update-freq",
        "remora.write",
    ]


def test_no_stepgen_timing_setp_for_any_joint(fragment):
    assert not any(
        keyword in s for s in fragment.setp for keyword in ("steplen", "stepspace", "dirhold", "dirsetup")
    )


def test_position_loop_and_enable_present_for_every_joint(fragment):
    for n in range(4):
        assert f"setp remora.joint.{n}.scale [JOINT_{n}]SCALE" in fragment.setp
        assert f"setp remora.joint.{n}.maxaccel [JOINT_{n}]STEPGEN_MAXACCEL" in fragment.setp
        assert f"net j{n}pos-cmd joint.{n}.motor-pos-cmd => remora.joint.{n}.pos-cmd" in wires(fragment)
        assert f"net j{n}pos-fb remora.joint.{n}.pos-fb => joint.{n}.motor-pos-fb" in wires(fragment)
        assert f"net j{n}enable joint.{n}.amp-enable-out => remora.joint.{n}.enable" in wires(fragment)


def test_joint_pins_never_become_hal_nets(fragment):
    for pin in ("PF13", "PF12", "PF14", "PG0", "PG1", "PF15", "PF11", "PG3", "PG5", "PF9", "PF10", "PG2"):
        assert not any(pin in n for n in wires(fragment)), pin
        assert not any(pin in s for s in fragment.setp), pin


def test_only_xyz_have_endstops_the_extruder_does_not(fragment):
    """`3Dprinter.hal` wires X/Y/Z only — joint 3 (extruder) has none."""
    for n, endstop_id in ((0, "endstop_x"), (1, "endstop_y"), (2, "endstop_z")):
        assert f"net {endstop_id}-sw => joint.{n}.home-sw-in" in wires(fragment)
    assert not any("joint.3.home-sw-in" in n for n in wires(fragment))


def test_endstop_writers_are_zero_padded_and_sequential(fragment):
    assert any("remora.input.00" in n for n in wires(fragment))
    assert any("remora.input.01" in n for n in wires(fragment))
    assert any("remora.input.02" in n for n in wires(fragment))


def test_firmware_config_carries_every_joint_and_endstop_module(fragment):
    """Module shapes verified against the real, working
    `machine_config/example/ender3/config.txt` — root is
    `{"Board": ..., "Modules": [...]}` (no top-level frequency block),
    steppers are `"Stepgen"`, endstops are `"Digital Pin"` (the space
    matters), heater/fan outputs get a `"PWM"` module, a declared
    `board_reset_pin` gets a `"Reset Pin"` module, and a "Generic 3950"
    sensor gets a `"Temperature"` module with the matching curve."""
    config_key = next(k for k in fragment.files if k.startswith("config_"))
    assert config_key == "config_mcu.txt"

    import json

    config = json.loads(fragment.files[config_key])
    assert config["Board"] == "BIGTREETECH OCTOPUS"
    assert "Thread" not in config

    reset_pins = [m for m in config["Modules"] if m["Type"] == "Reset Pin"]
    assert reset_pins == [
        {
            "Name": "reset_pin",
            "Thread": "Servo",
            "Type": "Reset Pin",
            "Comment": "Reset pin",
            "Pin": "PC_15",
        }
    ]

    steppers = [m for m in config["Modules"] if m["Type"] == "Stepgen"]
    assert len(steppers) == 4
    assert {m["Joint Number"] for m in steppers} == {0, 1, 2, 3}
    assert all(m["Step Pin"].count("_") == 1 for m in steppers)  # underscore-formatted

    digital_pins = [m for m in config["Modules"] if m["Type"] == "Digital Pin"]
    assert len(digital_pins) == 3
    assert {m["Comment"] for m in digital_pins} == {"endstop_x", "endstop_y", "endstop_z"}

    # 2 heater outputs + 1 referenced fan, all ANALOG_OUT -> PWM.
    pwm_modules = [m for m in config["Modules"] if m["Type"] == "PWM"]
    assert len(pwm_modules) == 3
    assert {m["SP[i]"] for m in pwm_modules} == {0, 1, 2}

    temperature_modules = [m for m in config["Modules"] if m["Type"] == "Temperature"]
    assert len(temperature_modules) == 2
    assert {m["Name"] for m in temperature_modules} == {"temp_bed", "temp_extruder"}
    for module in temperature_modules:
        assert module["Sensor"] == "Thermistor"
        assert module["Thermistor"]["beta"] == 3950
        assert module["Thermistor"]["r0"] == 100000
        assert module["Thermistor"]["t0"] == 25


def test_firmware_config_module_types_are_all_seen_in_the_real_reference_file(fragment):
    """Not a byte-for-byte diff (this fixture's ids/comments don't have
    to match the hand-written file's — only the shape does, same
    convention as the HAL comparison above), and this fixture declares
    no `[tmc2209 ...]` drivers (covered separately by
    `test_remora_driver_firmware_mapper.py`) so it can't cover every
    type the reference has — but every module `Type` this compiler
    *does* emit must be one the real, working `config.txt` actually
    ships, never an invented one."""
    import json

    reference = json.loads(REFERENCE_CONFIG.read_text(encoding="utf-8"))
    reference_types = {m["Type"] for m in reference["Modules"]}

    config = json.loads(fragment.files["config_mcu.txt"])
    generated_types = {m["Type"] for m in config["Modules"]}

    assert generated_types <= reference_types
    # Sanity: this fixture should still exercise most of the real shapes.
    assert len(generated_types) >= 4


def test_full_render_is_well_formed_hal_text():
    text = compile_machine_hal(PAYLOAD)
    assert text.count("loadrt remora-spi") == 1
    lines = [l for l in text.splitlines() if l.strip()]
    commands = ("loadusr ", "loadrt ", "addf ", "setp ", "net ", "#")
    assert all(l.startswith(commands) for l in lines), [l for l in lines if not l.startswith(commands)]
    # The board gets its config before the driver takes the SPI link.
    sync = lines.index("loadusr -w remora-upload --sync config_mcu.txt")
    assert sync < next(i for i, l in enumerate(lines) if l.startswith("loadrt remora-spi"))


# -- heaters -------------------------------------------------------------- #
#
# `3Dprinter.hal`'s real "PID controllers for heaters" section:
#
#   loadrt PIDcontroller names=PID-bed,PID-ext0
#   net bed-heater-SP  => remora.SP.0
#   net ext0-heater-SP => remora.SP.1
#   net ext0-cooling-SP => remora.SP.2
#   net bed-PV  => remora.PV.0
#   net ext0-PV => remora.PV.1
#   net remora-status => PID-bed.auto / PID-ext0.auto
#
# `heater_bed`/`heater_extruder` here (not "bed"/"ext0") since ids
# aren't required to match byte-for-byte — only the *shape* is.


def test_both_pid_loops_are_loaded(fragment):
    assert "loadrt PIDcontroller names=PID-heater_bed" in fragment.loadrt
    assert "loadrt PIDcontroller names=PID-heater_extruder" in fragment.loadrt


def test_full_render_merges_both_heaters_onto_one_loadrt_line():
    """The two raw fragment entries above are correct and expected —
    ``HeaterHalMapper`` has no way to know about the other heater's
    own ``loadrt``. But LinuxCNC's realtime loader can only load
    ``PIDcontroller`` once per session: two separate ``loadrt
    PIDcontroller`` lines in the *rendered* text fails at boot
    ("already exists"), exactly like the real reference file's single
    ``loadrt PIDcontroller names=PID-bed,PID-ext0`` documented above.
    This is the render-time merge (``render_hal``'s ``_merge_loadrt``)
    that turns the two fragment-level lines into one.
    """
    text = compile_machine_hal(PAYLOAD)
    assert "loadrt PIDcontroller names=PID-heater_bed,PID-heater_extruder" in text
    assert text.count("loadrt PIDcontroller") == 1


def test_analog_out_allocation_matches_the_reference_declaration_order(fragment):
    """bed's heater-SP, then extruder's heater-SP, then its cooling
    fan's SP — exactly the reference file's SP.0/SP.1/SP.2 order,
    because `tools[]` here is declared bed-then-extruder like the
    real machine's `PID-bed,PID-ext0`."""
    assert "net heater_bed-heater-SP => remora.SP.0" in wires(fragment)
    assert "net heater_extruder-heater-SP => remora.SP.1" in wires(fragment)
    assert "net fan_heater_extruder-SP => remora.SP.2" in wires(fragment)


def test_analog_in_allocation_matches_the_reference_declaration_order(fragment):
    assert "net bed-PV <= remora.PV.0" in wires(fragment)
    assert "net extruder-PV <= remora.PV.1" in wires(fragment)


def test_endstop_indices_are_unaffected_by_the_added_heaters(fragment):
    """The index-scoping fix this phase needed: heaters sitting between
    endstop requests must not shift `remora.input.NN` numbering."""
    assert "net endstop_x-sw remora.input.00" in wires(fragment)
    assert "net endstop_y-sw remora.input.01" in wires(fragment)
    assert "net endstop_z-sw remora.input.02" in wires(fragment)


def test_pid_auto_is_wired_off_the_link_watchdog_and_the_estop(fragment):
    for heater in ("heater_bed", "heater_extruder"):
        assert f"net remora-status => heater-{heater}.link-ok" in wires(fragment)
        assert f"net user-enable-out => heater-{heater}.enable" in wires(fragment)
        assert f"net {heater}-heat-ok <= heater-{heater}.heat-ok" in wires(fragment)
        assert f"net {heater}-heat-ok => PID-{heater}.auto" in wires(fragment)


def test_heater_faults_are_chained_into_the_estop_latch(fragment):
    """min / max temperature and thermal runaway of every heater -> one
    E-stop input: LinuxCNC's enable drops, the latch holds until reset."""
    assert "loadrt heater names=heater-heater_bed" in fragment.loadrt
    assert "loadrt heater names=heater-heater_extruder" in fragment.loadrt
    assert "net heater-fault-heater_bed <= heater-heater_bed.fault-out" in wires(fragment)
    assert "net heater-fault-heater_bed => heater-heater_extruder.fault-in" in wires(fragment)
    assert "net heater-fault <= heater-heater_extruder.fault-out" in wires(fragment)
    assert "net heater-fault => estop-latch.0.fault-in" in wires(fragment)
    assert "net remora-status <= remora.SPI-status => estop-latch.0.ok-in" in wires(fragment)
    assert "net estop-ext <= estop-latch.0.ok-out => iocontrol.0.emc-enable-in" in wires(fragment)


def test_heater_and_sensor_pins_never_become_hal_nets(fragment):
    for pin in ("PB7", "PE3", "PA0", "PA1", "PB1"):
        assert not any(pin in n for n in wires(fragment)), pin


def test_estop_fault_pin_on_the_remora_board_compiles_to_one_latched_enable_chain():
    """A power-loss input (`[estop] fault_pin`) on the Remora board ends
    up as a firmware input + estop_latch gating emc-enable-in once."""
    import copy

    payload = copy.deepcopy(PAYLOAD)
    payload["estop"] = {"fault_pin": "mcu:!PG11"}
    fragment = HalAssembler(payload).assemble()

    assert "loadrt estop_latch" in fragment.loadrt
    nets = "\n".join(wires(fragment))
    assert "net remora-status <= remora.SPI-status => estop-latch.0.ok-in" in wires(fragment)
    assert "estop-latch.0.ok-out => iocontrol.0.emc-enable-in" in nets
    assert nets.count("iocontrol.0.emc-enable-in") == 1
    assert any(re.match(r"net estop-fault remora\.input\.\d+\.not\b", n) for n in wires(fragment))

"""Tests for the machine template generator.

Covers:

* ``build_pin_catalog`` introspection of the frozen pin-container
  dataclasses (readonly / readwrite / static / unconnected / nested).
* ``render_ini_template`` / ``render_hal_template`` output contracts.
* ``generate_machine_templates``: artifact set, machine-exists guard,
  confirm_override, nested target folders, path-safety.
* The ``/machines/*`` router surface (tree, generate + 409 flow, CRUD).
"""

from __future__ import annotations

import importlib

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from tests._module_app_factory import build_module_app
from tests.hal_wires import wires

PROFILE_BODY = (
    "[mcu]\n"
    "connection: remora-spi\n\n"
    "[machine]\n"
    "kinematics: cartesian\n"
    "max_velocity: 300\n\n"
    "[stepper_x]\n"
    "step_pin: PF13\n"
    "dir_pin: PF12\n"
    "enable_pin: !PF14\n"
    "microsteps: 16\n"
    "rotation_distance: 40\n"
    "position_endstop: 0\n"
    "position_max: 300\n\n"
    "[estop]\n"
)


# ---------------------------------------------------------------------- #
# Fixtures                                                                #
# ---------------------------------------------------------------------- #

@pytest.fixture()
def isolated_roots(tmp_path):
    """Fresh profiles/ + machines/ roots plus seeded profile."""
    profiles = tmp_path / "profiles"
    machines = tmp_path / "machines"
    profiles.mkdir()
    machines.mkdir()
    (profiles / "my_machine.cfg").write_text(PROFILE_BODY, encoding="utf-8")
    return {"root": tmp_path, "profiles": profiles, "machines": machines}


@pytest.fixture()
def machine_app(tmp_data_root, clean_env, isolated_roots, monkeypatch):
    """Machineconfig app with the router-level factories re-bound to
    the isolated roots (deterministic — no real-tree access)."""
    from domain_file_services import ConfigFileService, MachineFileService
    import routers.machineconfig as router_module

    config_service = ConfigFileService(root=isolated_roots["profiles"])
    machine_service = MachineFileService(root=isolated_roots["machines"])
    monkeypatch.setattr(router_module, "get_config_service", lambda: config_service)
    monkeypatch.setattr(router_module, "get_machine_service", lambda: machine_service)

    app = build_module_app("machineconfig", tmp_data_root)
    return app


# ---------------------------------------------------------------------- #
# Pin catalog                                                             #
# ---------------------------------------------------------------------- #

def _spindle_container():
    from dtos.EStopDto import EStopPin
    from dtos.pins.HalPin import HalDataType
    from dtos.pins.ReadOnlyDynamicHalPin import ReadOnlyDynamicHalPin
    from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
    from dtos.pins.StaticHalPin import StaticHalPin
    from dtos.tools.SpindleDigitalDto import SpindleDigitalPins

    return (
        SpindleDigitalPins(
            id="spindle_digital",
            spindle_at_speed=ReadOnlyDynamicHalPin("spindle-at-speed", HalDataType.BIT, ""),
            actual_rpm=ReadOnlyDynamicHalPin("rpm-out", HalDataType.FLOAT, ""),
            min_rpm=StaticHalPin(0),
            max_rpm=StaticHalPin(24000),
            override=ReadWriteDynamicHalPin("override", HalDataType.S32, ""),
        ),
        EStopPin("estop", ReadWriteDynamicHalPin("estop", HalDataType.BIT, "")),
    )


def test_pin_catalog_introspects_directions():
    from services.machinetemplates import build_pin_catalog

    spindle, estop = _spindle_container()
    catalog = build_pin_catalog(
        tool_containers=[spindle],
        sensor_containers=[],
        state_containers=[estop],
    )

    assert catalog.total_pins() == 14
    assert catalog.groups() == ["tools", "state"]

    tools = catalog.for_group("tools")[0]
    assert tools.container == "SpindleDigitalPins"
    assert tools.owner_id == "spindle_digital"

    by_field = {p.field: p for p in tools.pins}

    at_speed = by_field["spindle_at_speed"]
    assert at_speed.kind == "readonly"
    assert at_speed.direction == "in"
    assert at_speed.pin_name == "webgui.spindle-at-speed"
    assert at_speed.hal_type == "BIT"
    assert "vfdmod.spindle-at-speed" in at_speed.connect_hint

    override_pin = by_field["override"]
    assert override_pin.kind == "readwrite"
    assert override_pin.direction == "out"
    assert override_pin.short_pin == "override"

    max_rpm = by_field["max_rpm"]
    assert max_rpm.kind == "static"
    assert max_rpm.value == "24000"
    assert max_rpm.direction == ""

    # Fields the runtime mapper left blank stay listed as placeholders.
    assert by_field["spindle_forward"].kind == "unconnected"

    state = catalog.for_group("state")[0]
    estop_pin = state.pins[0]
    assert estop_pin.field == "pressed"
    assert estop_pin.direction == "out"
    assert estop_pin.pin_name == "webgui.estop"


def test_pin_catalog_flattens_nested_heater():
    from dtos.pins.HalPin import HalDataType
    from dtos.pins.ReadWriteDynamicHalPin import ReadWriteDynamicHalPin
    from dtos.tools.ExtruderDto import ExtruderPins
    from dtos.tools.HeaterDto import HeaterPins
    from services.machinetemplates import build_pin_catalog

    container = ExtruderPins(
        id="extruder",
        heater=HeaterPins(
            id="heater",
            target_temperature=ReadWriteDynamicHalPin("target-temperature", HalDataType.FLOAT, ""),
        ),
        position=ReadWriteDynamicHalPin("extruder_position", HalDataType.FLOAT, ""),
    )
    catalog = build_pin_catalog(
        tool_containers=[container], sensor_containers=[], state_containers=[]
    )
    fields = {p.field: p for p in catalog.containers[0].pins}
    assert "heater.target_temperature" in fields
    assert "position" in fields
    # Nested leaves keep their own container class for hint lookup.
    assert fields["heater.target_temperature"].container == "HeaterPins"
    assert "PID" in fields["heater.target_temperature"].connect_hint


def test_pin_catalog_default_uses_active_hardware_json(monkeypatch, isolated_roots):
    """The default source is the active hardware.json via the shared layer.

    The pre-split version read the machine services' cached pin
    containers; those services now live in the machine backend. The
    catalog instead rebuilds containers from the config mappers, so
    patching the default builder drives the default path.
    """
    pin_catalog_mod = importlib.import_module("services.machinetemplates.PinCatalog")  # the module, not the same-named class
    from services.machinetemplates import build_pin_catalog

    spindle, estop = _spindle_container()

    def fake_build_default_containers():
        return [spindle], [], [estop]

    monkeypatch.setattr(
        pin_catalog_mod, "_build_default_containers", fake_build_default_containers
    )

    catalog = build_pin_catalog(sensor_containers=[])
    assert any(c.container == "SpindleDigitalPins" for c in catalog.containers)
    assert any(c.container == "EStopPin" for c in catalog.containers)


# ---------------------------------------------------------------------- #
# Template renderers                                                      #
# ---------------------------------------------------------------------- #

def test_render_hal_template_is_inert_documentation():
    from services.machinetemplates import build_pin_catalog, render_hal_template

    spindle, estop = _spindle_container()
    catalog = build_pin_catalog(
        tool_containers=[spindle], sensor_containers=[], state_containers=[estop]
    )
    text = render_hal_template("my_machine", catalog)

    assert "TEMPLATE - NOT FUNCTIONAL" in text
    assert "Machine: my_machine" in text
    # Every live line is a comment (inert template).
    live = [l for l in text.splitlines() if l and not l.startswith("#")]
    assert live == []
    assert "net spindle_at_speed => webgui.spindle-at-speed" in text
    assert "net override <= webgui.override" in text
    assert "static config constant = 24000" in text
    assert "config.txt" in text  # the do-not-flash note


def _axis(letter, *joint_numbers, max_velocity=50.0, max_limit=300.0):
    from models.machineconfig.LinuxCNCModels import Axis, Joint

    joints = [
        Joint(joint_number=n, axis_letter=letter, max_velocity=max_velocity, max_limit=max_limit)
        for n in joint_numbers
    ]
    return Axis(
        letter=letter,
        joints=joints,
        max_velocity=max_velocity,
        max_acceleration=400.0,
        min_limit=0.0,
        max_limit=max_limit,
    )


def test_render_ini_template_is_live_and_loadable():
    """The rendered INI is a real, loadable config — not a commented
    skeleton — with every axis/joint section populated live."""
    from services.machinetemplates import render_ini_template

    axes = [_axis("X", 0), _axis("Y", 1), _axis("Z", 2)]
    text = render_ini_template("my_machine", axes)

    assert "MACHINE = my_machine" in text
    assert "DEBUG = 0" in text
    assert "VERSION = 1.1" in text
    assert "[KINS]" in text
    assert "JOINTS = 3" in text
    assert "KINEMATICS = trivkins coordinates=XYZ" in text
    assert "[HAL]" in text
    assert "HALFILE = machine.hal" in text
    assert "HALFILE = custom.hal" in text
    # user.hal after machine.hal (its signals exist), before custom.hal.
    assert text.index("HALFILE = machine.hal") < text.index("HALFILE = user.hal") < text.index("HALFILE = custom.hal")
    assert "POSTGUI_HALFILE = postgui_call_list.hal" in text
    # start_network.sh runs from the linuxcnc-ui-cert systemd unit
    # (install.sh), not as a LinuxCNC [APPLICATIONS] APP.
    assert "[APPLICATIONS]" not in text
    assert "[EMCIO]" in text
    assert "TOOL_TABLE = tool.tbl" in text

    # Axis/joint sections are live (uncommented) with real values.
    assert "[AXIS_X]" in text
    assert "[JOINT_0]" in text
    assert "MAX_VELOCITY = 50.0" in text
    for line in text.splitlines():
        assert not line.startswith("# ["), f"section line is commented out: {line!r}"


def test_axis_z_gets_offset_av_ratio_for_pause_and_inspect_but_x_and_y_do_not():
    """`PauseInspectWebguiMapper` always wires `axis.z.eoffset-*` (see
    `.agent/component/pause_inspect.md` § 3) — without a nonzero
    `[AXIS_Z] OFFSET_AV_RATIO`, LinuxCNC reserves zero velocity/accel
    budget for that motion and the Z lift silently never moves the
    axis, no error. Manually verified against a real machine. X/Y have
    no eoffset wiring, so they must not get the key at all."""
    from services.machinetemplates import render_ini_template

    axes = [_axis("X", 0), _axis("Y", 1), _axis("Z", 2)]
    text = render_ini_template("my_machine", axes)

    sections = text.split("[AXIS_")
    x_section = next(s for s in sections if s.startswith("X]"))
    y_section = next(s for s in sections if s.startswith("Y]"))
    z_section = next(s for s in sections if s.startswith("Z]"))

    assert "OFFSET_AV_RATIO = 0.2" in z_section
    assert "OFFSET_AV_RATIO" not in x_section
    assert "OFFSET_AV_RATIO" not in y_section


def test_tool_table_template_pre_registers_every_tool_1_to_99():
    """LinuxCNC's `io` process hard-errors ("Requested tool not
    found") on a `T<n> M6` naming a tool absent from tool.tbl — but a
    hardware tool-length-setter workflow measures the real Z offset
    live during the M6 macro (a `G10 L1` overwriting this row in
    memory), so there's nothing meaningful to hand-type here. Every
    tool number 1-99 must resolve regardless of which physical tools
    are actually loaded; format verified against the real, working
    reference machine's own table
    (`machine_config/example/PrintNC-WEBGUI/tool.tbl`:
    `T<n> P<n> Z<val> D<val> ;<comment>`)."""
    from services.machinetemplates.generator import TOOL_TABLE_TEMPLATE

    lines = [
        line for line in TOOL_TABLE_TEMPLATE.splitlines() if line and not line.startswith(";")
    ]
    assert len(lines) == 99
    for n, line in enumerate(lines, start=1):
        assert line.startswith(f"T{n} P{n} Z0.0 D0.0"), line


def test_render_ini_template_multi_joint_axis_repeats_letter():
    """A dual-motor axis (e.g. a gantry Y) emits one [JOINT_N] per
    motor and repeats its letter in the trivkins coordinates string."""
    from services.machinetemplates import render_ini_template

    axes = [_axis("X", 0), _axis("Y", 1, 2), _axis("Z", 3)]
    text = render_ini_template("gantry", axes)

    assert "JOINTS = 4" in text
    assert "KINEMATICS = trivkins coordinates=XYYZ" in text
    assert "COORDINATES = XYYZ" in text
    assert "[JOINT_1]" in text
    assert "[JOINT_2]" in text


def test_render_ini_template_emits_a_pid_section_per_pid_heater():
    """Bug: `HeaterHalMapper` writes `setp PID-<id>.KP [<SECTION>]
    PID_KP` into machine.hal — an ini-var *reference*. Without a
    matching `[<SECTION>]` block in machine.ini every gain silently
    resolves to nothing."""
    from services.machinetemplates import render_ini_template

    tools = [
        {
            "id": "heater_bed",
            "type": "heated_bed",
            "control": "pid",
            "pid_kp": 20.0,
            "pid_ki": 1.5,
            "pid_kd": 5.0,
            "min_temp": 0.0,
            "max_temp": 130.0,
        },
        {
            "id": "heater_extruder",
            "type": "extruder",
            "control": "pid",
            "pid_kp": 22.2,
            "pid_ki": 1.08,
            "pid_kd": 114.0,
            "min_temp": 0.0,
            "max_temp": 300.0,
        },
    ]
    text = render_ini_template("printer", [_axis("X", 0)], tools)

    assert "[HEATER_BED]" in text
    assert "PID_KP = 20.0" in text
    assert "PID_KI = 1.5" in text
    assert "PID_KD = 5.0" in text
    assert "PID_SPMIN = 0.0" in text
    assert "PID_SPMAX = 130.0" in text
    assert "PID_CVMIN = 0.0" in text
    assert "PID_CVMAX = 100.0" in text
    assert "PID_DIR = 0" in text
    assert "PID_PONM = 1" in text

    assert "[HEATER_EXTRUDER]" in text
    assert "PID_KP = 22.2" in text
    assert "PID_SPMAX = 300.0" in text


def test_heater_min_temp_is_never_a_set_point_floor():
    """`min_temp` is a sensor-fault limit: as PID_SPMIN it would hold the
    heater at min_temp with the target at 0 (heating with nothing set)."""
    from services.machinetemplates import render_ini_template

    tools = [{"id": "heater_extruder", "type": "extruder", "control": "pid",
              "min_temp": 15.0, "max_temp": 280.0}]
    text = render_ini_template("printer", [_axis("X", 0)], tools)
    assert "PID_SPMIN = 0.0" in text
    assert "PID_SPMIN = 15.0" not in text


def test_render_ini_template_skips_watermark_heaters():
    """`HeaterHalMapper._watermark_loop` uses literals throughout — no
    ini-var references, so no section is needed (or emitted)."""
    from services.machinetemplates import render_ini_template

    tools = [{"id": "heater_bed", "type": "heated_bed", "control": "watermark"}]
    text = render_ini_template("printer", [_axis("X", 0)], tools)
    assert "[HEATER_BED]" not in text


def test_render_ini_template_without_tools_is_unaffected():
    """The `tools` parameter is additive — omitting it entirely (the
    pre-existing call shape) must render exactly as before."""
    from services.machinetemplates import render_ini_template

    text = render_ini_template("printer", [_axis("X", 0)])
    assert "PID_" not in text


# ---------------------------------------------------------------------- #
# generate_machine_templates                                              #
# ---------------------------------------------------------------------- #

def test_generate_writes_full_template_set(isolated_roots):
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import GENERATED_FILES, generate_machine_templates

    result = generate_machine_templates(
        "my_machine.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )

    assert result.machine == "my_machine"
    names = [Path(f).name for f in result.files]
    assert sorted(names) == sorted([*GENERATED_FILES, "config_mcu.txt"])

    configs = isolated_roots["machines"] / "my_machine" / "configs"
    # Source copy is verbatim.
    assert (configs / "machine.cfg").read_text(encoding="utf-8") == PROFILE_BODY
    # hardware.json is the real contract.
    import json

    payload = json.loads((configs / "hardware.json").read_text(encoding="utf-8"))
    assert payload["machine"] == "my_machine"
    assert [a["id"] for a in payload["axes"]] == ["x"]
    # No Remora flash payload.
    assert not (configs / "config.txt").exists()

    # machine.ini is live and loadable — not the old commented skeleton.
    ini = (configs / "machine.ini").read_text(encoding="utf-8")
    assert "MACHINE = my_machine" in ini
    assert "[AXIS_X]" in ini
    assert "[JOINT_0]" in ini

    # custom.hal always loads webgui and sources webgui_connections.hal.
    custom_hal = (configs / "custom.hal").read_text(encoding="utf-8")
    assert "loadusr -W -n webgui" in custom_hal
    assert custom_hal.strip().endswith("source webgui_connections.hal")

    # webgui_connections.hal ships as a starter file.
    assert (configs / "webgui_connections.hal").exists()
    assert (configs / "postgui_call_list.hal").exists()

    # tool.tbl pre-registers every tool number a program could name,
    # zeroed for a dynamic hardware tool-length-setter workflow.
    tool_tbl = (configs / "tool.tbl").read_text(encoding="utf-8")
    assert "T1 P1 Z0.0 D0.0" in tool_tbl
    assert "T99 P99 Z0.0 D0.0" in tool_tbl
    assert "T100" not in tool_tbl


NO_MCU_BODY = PROFILE_BODY.replace("[mcu]\nconnection: remora-spi\n\n", "")


def test_generate_refuses_a_machine_that_does_not_compile(isolated_roots):
    """No `[mcu]` -> `E_NO_MCU`: the generate fails with every
    diagnostic instead of writing a non-functional machine."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import MachineInvalidError, generate_machine_templates

    (isolated_roots["profiles"] / "broken.cfg").write_text(NO_MCU_BODY, encoding="utf-8")
    with pytest.raises(MachineInvalidError) as excinfo:
        generate_machine_templates(
            "broken.cfg",
            config_service=ConfigFileService(root=isolated_roots["profiles"]),
            machine_service=MachineFileService(root=isolated_roots["machines"]),
        )

    assert excinfo.value.machine == "broken"
    assert "E_NO_MCU" in {d.code for d in excinfo.value.diagnostics}
    assert all(d.is_error for d in excinfo.value.diagnostics)
    assert not (isolated_roots["machines"] / "broken").exists()


def test_a_failed_regenerate_leaves_the_existing_machine_untouched(isolated_roots):
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import MachineInvalidError, generate_machine_templates

    services = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    generate_machine_templates("my_machine.cfg", **services)
    configs = isolated_roots["machines"] / "my_machine" / "configs"
    before = {p.name: p.read_bytes() for p in configs.iterdir()}

    (isolated_roots["profiles"] / "my_machine.cfg").write_text(NO_MCU_BODY, encoding="utf-8")
    with pytest.raises(MachineInvalidError):
        generate_machine_templates("my_machine.cfg", confirm_override=True, **services)

    assert {p.name: p.read_bytes() for p in configs.iterdir()} == before


def test_generate_writes_real_compiled_hal_when_the_machine_validates(isolated_roots):
    """A profile with a real `[mcu]` compiles — `machine.hal` becomes
    genuinely functional HAL, not a commented catalog, with the pin
    catalog trailing as a reference appendix instead."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    profile = (
        "[mcu]\n"
        "connection: remora-spi\n\n"
        "[machine]\n"
        "kinematics: cartesian\n"
        "max_velocity: 300\n\n"
        "[stepper_x]\n"
        "step_pin: PF13\n"
        "dir_pin: PF12\n"
        "enable_pin: !PF14\n"
        "microsteps: 16\n"
        "rotation_distance: 40\n"
        "position_endstop: 0\n"
        "position_max: 300\n\n"
        "[estop]\n"
    )
    (isolated_roots["profiles"] / "compilable.cfg").write_text(profile, encoding="utf-8")

    generate_machine_templates(
        "compilable.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )

    hal = (isolated_roots["machines"] / "compilable" / "configs" / "machine.hal").read_text(
        encoding="utf-8"
    )
    assert "loadrt remora-spi" in hal
    assert "remora.joint.0.scale" in hal
    # Real, live lines exist now — not everything commented.
    live = [l for l in hal.splitlines() if l.strip() and not l.strip().startswith("#")]
    assert live
    # Fully generated: a short header, no pin catalog appendix.
    assert hal.startswith("# machine.hal - machine HAL")
    assert "AUTO-GENERATED" in hal
    assert "webgui.spindle-at-speed" not in hal
    assert "TEMPLATE - NOT FUNCTIONAL" not in hal

    # The Remora firmware payload is written too, keyed by MCU id.
    configs = isolated_roots["machines"] / "compilable" / "configs"
    config_txt = (configs / "config_mcu.txt").read_text(encoding="utf-8")
    assert '"Joint Number": 0' in config_txt


def test_generate_numbers_the_extruder_joint_correctly_and_writes_its_pid_section(
    isolated_roots,
):
    """End-to-end regression for two real bugs found in the generated
    `machine.ini`: the extruder joint was always numbered 0 (colliding
    with X's own `[JOINT_0]`) instead of continuing the X/Y/Z
    sequence, and no `[HEATER_EXTRUDER]` PID section existed at all —
    `machine.hal`'s `setp PID-heater_extruder.KP [HEATER_EXTRUDER]
    PID_KP` referenced a section that was never written."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    profile = (
        "[mcu]\nconnection: remora-spi\n\n"
        "[stepper_x]\nstep_pin: PF13\ndir_pin: PF12\nrotation_distance: 40\nposition_max: 300\n\n"
        "[stepper_y]\nstep_pin: PG0\ndir_pin: PG1\nrotation_distance: 40\nposition_max: 300\n\n"
        "[stepper_z]\nstep_pin: PG2\ndir_pin: PG3\nrotation_distance: 40\nposition_max: 300\n\n"
        "[extruder]\n"
        "step_pin: PC9\ndir_pin: PC8\nrotation_distance: 33.5\n"
        "heater_pin: PE3\nsensor_pin: PA1\ncontrol: pid\n"
        "pid_Kp: 22.2\npid_Ki: 1.08\npid_Kd: 114\nmin_temp: 0\nmax_temp: 250\n\n"
        "[estop]\n"
    )
    (isolated_roots["profiles"] / "printer.cfg").write_text(profile, encoding="utf-8")

    generate_machine_templates(
        "printer.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )

    configs = isolated_roots["machines"] / "printer" / "configs"
    ini = (configs / "machine.ini").read_text(encoding="utf-8")

    assert "[JOINT_0]" in ini
    assert "[JOINT_1]" in ini
    assert "[JOINT_2]" in ini
    assert "[JOINT_3]" in ini
    # Exactly one of each — the old bug produced two `[JOINT_0]` blocks.
    assert ini.count("[JOINT_0]") == 1
    assert ini.count("[JOINT_3]") == 1

    assert "[HEATER_EXTRUDER]" in ini
    assert "PID_KP = 22.2" in ini
    assert "PID_SPMAX = 250.0" in ini

    hal = (configs / "machine.hal").read_text(encoding="utf-8")
    assert "setp PID-heater_extruder.KP [HEATER_EXTRUDER]PID_KP" in hal
    # The section this line references really does exist in machine.ini.
    assert "[HEATER_EXTRUDER]" in ini


def test_generate_gives_each_remora_board_its_own_config_txt(isolated_roots):
    """Two Remora MCUs on one machine — a second board's firmware
    payload must never overwrite the first's `config.txt`."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    profile = (
        "[mcu mcu_a]\n"
        "connection: remora-spi\n\n"
        "[mcu mcu_b]\n"
        "connection: remora-spi\n\n"
        "[stepper_x]\n"
        "step_pin: mcu_a:PF13\n"
        "dir_pin: mcu_a:PF12\n"
        "enable_pin: mcu_a:PF14\n"
        "rotation_distance: 40\n"
        "position_max: 300\n\n"
        "[stepper_y]\n"
        "step_pin: mcu_b:PG0\n"
        "dir_pin: mcu_b:PG1\n"
        "enable_pin: mcu_b:PF15\n"
        "rotation_distance: 40\n"
        "position_max: 300\n\n"
        "[estop]\n"
    )
    (isolated_roots["profiles"] / "dual_board.cfg").write_text(profile, encoding="utf-8")

    result = generate_machine_templates(
        "dual_board.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )

    configs = isolated_roots["machines"] / "dual_board" / "configs"
    assert (configs / "config_mcu_a.txt").exists()
    assert (configs / "config_mcu_b.txt").exists()

    config_a = (configs / "config_mcu_a.txt").read_text(encoding="utf-8")
    config_b = (configs / "config_mcu_b.txt").read_text(encoding="utf-8")
    assert '"Name": "stepper_x"' in config_a
    assert '"Name": "stepper_y"' not in config_a
    assert '"Name": "stepper_y"' in config_b
    assert '"Name": "stepper_x"' not in config_b

    # Both sidecars are reported back to the caller too.
    assert "dual_board/configs/config_mcu_a.txt" in result.files
    assert "dual_board/configs/config_mcu_b.txt" in result.files


def test_generate_multi_motor_axis_emits_one_joint_per_motor(isolated_roots):
    """A dual-motor axis (``[stepper_y]`` + ``[stepper_y1]``) must
    render as one AXIS_Y with two [JOINT_N] blocks — not as two
    separate (bogus) axes — in both hardware.json and machine.ini."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    (isolated_roots["profiles"] / "gantry.cfg").write_text(
        "[mcu]\nconnection: remora-spi\n\n"
        "[stepper_x]\nstep_pin: PA0\ndir_pin: PA1\nposition_max: 300\n\n"
        "[stepper_y]\nstep_pin: PA2\ndir_pin: PA3\nposition_max: 400\n\n"
        "[stepper_y1]\nstep_pin: PA4\ndir_pin: PA5\nposition_max: 400\n\n"
        "[stepper_z]\nstep_pin: PA6\ndir_pin: PA7\nposition_max: 100\n\n"
        "[estop]\n",
        encoding="utf-8",
    )

    result = generate_machine_templates(
        "gantry.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )

    configs = isolated_roots["machines"] / result.machine / "configs"

    import json

    payload = json.loads((configs / "hardware.json").read_text(encoding="utf-8"))
    axes_by_id = {a["id"]: a for a in payload["axes"]}
    assert sorted(axes_by_id) == ["x", "y", "z"]  # "y1" is NOT its own axis
    assert len(axes_by_id["y"]["joint_numbers"]) == 2
    joint_ids = {j["id"] for j in payload["joints"]}
    assert {"stepper_y", "stepper_y1"} <= joint_ids

    ini = (configs / "machine.ini").read_text(encoding="utf-8")
    assert "[AXIS_Y]" in ini
    assert "[AXIS_Y1]" not in ini
    assert "coordinates=XYYZ" in ini
    assert "JOINTS = 4" in ini


def test_generate_existing_machine_raises_without_confirm(isolated_roots):
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import MachineExistsError, generate_machine_templates

    kwargs = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    generate_machine_templates("my_machine.cfg", **kwargs)

    from services.machinetemplates import GENERATED_FILES

    with pytest.raises(MachineExistsError) as excinfo:
        generate_machine_templates("my_machine.cfg", **kwargs)
    assert excinfo.value.machine == "my_machine"
    assert len(excinfo.value.existing_files) == len(GENERATED_FILES) + 1  # + config_mcu.txt

    # confirm_override replaces the set (still the full artifact set).
    result = generate_machine_templates("my_machine.cfg", confirm_override=True, **kwargs)
    assert len(result.files) == len(GENERATED_FILES) + 1  # + config_mcu.txt


def test_generate_into_nested_target_folder(isolated_roots):
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    result = generate_machine_templates(
        "my_machine.cfg",
        target_folder="workshop/mills",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    assert result.target_folder == "workshop/mills"
    assert (isolated_roots["machines"] / "workshop" / "mills" / "my_machine" / "configs" / "machine.hal").exists()

    # A second machine of the same name in a different folder is fine.
    result2 = generate_machine_templates(
        "my_machine.cfg",
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    assert result2.files[0].startswith("my_machine/")


def test_generate_rejects_bad_paths(isolated_roots):
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    kwargs = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    with pytest.raises(FileNotFoundError):
        generate_machine_templates("missing.cfg", **kwargs)
    with pytest.raises(ValueError):
        generate_machine_templates("../escape.cfg", **kwargs)
    with pytest.raises(ValueError):
        generate_machine_templates("my_machine.cfg", target_folder="../up", **kwargs)


# ---------------------------------------------------------------------- #
# Router surface                                                          #
# ---------------------------------------------------------------------- #

def test_machines_tree_and_generate_roundtrip(machine_app, isolated_roots):
    client = TestClient(machine_app)

    resp = client.get("/api/v1/modules/machineconfig/machines/tree")
    assert resp.status_code == 200
    assert resp.json()["root"] == "machines"
    assert resp.json()["entries"] == []

    resp = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={"profile_path": "my_machine.cfg"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "ok"
    assert body["machine"] == "my_machine"
    from services.machinetemplates import GENERATED_FILES

    assert sorted(f["name"] for f in body["files"]) == sorted([*GENERATED_FILES, "config_mcu.txt"])

    resp = client.get("/api/v1/modules/machineconfig/machines/tree")
    paths = [e["path"] for e in resp.json()["entries"]]
    assert "my_machine" in paths
    assert "my_machine/configs/machine.hal" in paths
    # Template files are editable (not read-only).
    hal_entry = next(e for e in resp.json()["entries"] if e["path"] == "my_machine/configs/machine.hal")
    assert hal_entry["read_only"] is False


def test_generate_machine_exists_conflict_flow(machine_app, isolated_roots):
    client = TestClient(machine_app)
    payload = {"profile_path": "my_machine.cfg"}

    first = client.post("/api/v1/modules/machineconfig/machines/generate", json=payload)
    assert first.status_code == 200

    conflict = client.post("/api/v1/modules/machineconfig/machines/generate", json=payload)
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert detail["kind"] == "machine_exists"
    assert detail["machine"] == "my_machine"
    from services.machinetemplates import GENERATED_FILES

    assert len(detail["existing"]) == len(GENERATED_FILES) + 1  # + config_mcu.txt

    override = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={**payload, "confirm_override": True},
    )
    assert override.status_code == 200


def test_generate_answers_422_with_every_diagnostic_for_an_invalid_machine(
    machine_app, isolated_roots
):
    (isolated_roots["profiles"] / "broken.cfg").write_text(NO_MCU_BODY, encoding="utf-8")

    response = TestClient(machine_app).post(
        "/api/v1/modules/machineconfig/machines/generate", json={"profile_path": "broken.cfg"}
    )

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert (detail["kind"], detail["machine"]) == ("machine_invalid", "broken")
    assert {"code": "E_NO_MCU", "where": None, "message": "The machine declares no MCU."} in detail["diagnostics"]
    assert any(d["where"] == "stepper_x" for d in detail["diagnostics"])


def test_generate_main_machine_conflict_flow(machine_app, isolated_roots, monkeypatch):
    """While LinuxCNC runs the main machine, regenerating it is refused —
    a 403, not the 409 override-confirm flow, since no confirm_override
    makes it succeed. Stopped, it regenerates like any other machine."""
    import routers.machineconfig as router_module

    client = TestClient(machine_app)
    payload = {"profile_path": "my_machine.cfg"}

    first = client.post("/api/v1/modules/machineconfig/machines/generate", json=payload)
    assert first.status_code == 200

    def lifecycle(running):
        return lambda: type("_Stub", (), {
            "default_machine": staticmethod(lambda: "my_machine"),
            "is_running": staticmethod(lambda: running),
        })()

    monkeypatch.setattr(router_module, "get_machine_lifecycle_service", lifecycle(False))
    stopped = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={**payload, "confirm_override": True},
    )
    assert stopped.status_code == 200

    monkeypatch.setattr(router_module, "get_machine_lifecycle_service", lifecycle(True))

    protected = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={**payload, "confirm_override": True},
    )
    assert protected.status_code == 403
    detail = protected.json()["detail"]
    assert detail["kind"] == "main_machine_protected"
    assert detail["machine"] == "my_machine"


def test_generate_missing_profile_returns_404(machine_app, isolated_roots):
    client = TestClient(machine_app)
    resp = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={"profile_path": "nope.cfg"},
    )
    assert resp.status_code == 404


def test_generate_profile_escape_returns_400(machine_app, isolated_roots):
    client = TestClient(machine_app)
    resp = client.post(
        "/api/v1/modules/machineconfig/machines/generate",
        json={"profile_path": "../escape.cfg"},
    )
    assert resp.status_code == 400


def test_machines_crud_roundtrip(machine_app, isolated_roots):
    client = TestClient(machine_app)
    base = "/api/v1/modules/machineconfig/machines"

    resp = client.post(f"{base}/folder", json={"path": "notes"})
    assert resp.status_code == 200
    resp = client.post(f"{base}/file", json={"path": "notes/readme.txt"})
    assert resp.status_code == 200
    resp = client.put(f"{base}/content", params={"path": "notes/readme.txt"}, json={"content": "hello"})
    assert resp.status_code == 200
    resp = client.get(f"{base}/content", params={"path": "notes/readme.txt"})
    assert resp.status_code == 200
    assert resp.json()["content"] == "hello"
    resp = client.put(f"{base}/rename", json={"source": "notes/readme.txt", "destination": "notes/done.txt"})
    assert resp.status_code == 200
    resp = client.delete(f"{base}/entry", params={"path": "notes/done.txt"})
    assert resp.status_code == 200
    resp = client.delete(f"{base}/entry", params={"path": "notes"})
    assert resp.status_code == 200

    # Non-empty folder deletion surfaces 400.
    client.post(f"{base}/folder", json={"path": "busy"})
    client.post(f"{base}/file", json={"path": "busy/child.cfg"})
    resp = client.delete(f"{base}/entry", params={"path": "busy"})
    assert resp.status_code == 400


def test_regenerate_keeps_user_hal(isolated_roots):
    """user.hal is the operator's own: seeded once, never rewritten."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates
    from services.machinetemplates.generator import USER_HAL_TEMPLATE

    kwargs = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    generate_machine_templates("my_machine.cfg", **kwargs)
    user_hal = isolated_roots["machines"] / "my_machine" / "configs" / "user.hal"
    assert user_hal.read_text(encoding="utf-8") == USER_HAL_TEMPLATE

    user_hal.write_text("loadusr -Wn mysensor mysensor-program\n", encoding="utf-8")
    generate_machine_templates("my_machine.cfg", confirm_override=True, **kwargs)
    assert user_hal.read_text(encoding="utf-8") == "loadusr -Wn mysensor mysensor-program\n"


def test_regenerate_keeps_calibration_ini(isolated_roots):
    """calibration.ini holds measured values: a regenerate keeps it (#130)."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates

    kwargs = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    generate_machine_templates("my_machine.cfg", **kwargs)
    calibration = isolated_roots["machines"] / "my_machine" / "configs" / "calibration.ini"
    calibration.write_text("[PROBE]\nZ_OFFSET = 1.234\n", encoding="utf-8")
    generate_machine_templates("my_machine.cfg", confirm_override=True, **kwargs)
    assert calibration.read_text(encoding="utf-8") == "[PROBE]\nZ_OFFSET = 1.234\n"


def test_ini_lists_shared_m_codes_and_home_positions():
    from domain_file_services import paths
    from services.machinetemplates.ini_template_generator import render_ini_template

    axes = [_axis("X", 0), _axis("Y", 1), _axis("Z", 2)]
    text = render_ini_template("my_machine", axes)
    sub_path = next(l for l in text.splitlines() if l.startswith("SUBROUTINE_PATH = "))
    assert str(paths.M_CODES_DIR).replace("\\", "/") in sub_path
    assert "[UI_HOME]" in text
    block = text.split("[UI_HOME]", 1)[1].split("\n\n", 1)[0]
    assert [l.split(" = ")[0] for l in block.strip().splitlines()] == ["X", "Y", "Z"]


def test_regenerate_keeps_the_previous_configs_and_restores_on_failure(isolated_roots, monkeypatch):
    """The old configs/ is kept as configs.previous/; a write that fails
    halfway puts the old files back instead of leaving half a machine."""
    from domain_file_services import ConfigFileService, MachineFileService
    from services.machinetemplates import generate_machine_templates
    import services.machinetemplates.generator as generator

    kwargs = dict(
        config_service=ConfigFileService(root=isolated_roots["profiles"]),
        machine_service=MachineFileService(root=isolated_roots["machines"]),
    )
    generate_machine_templates("my_machine.cfg", **kwargs)
    configs = isolated_roots["machines"] / "my_machine" / "configs"
    (configs / "machine.hal").write_text("# the working one\n", encoding="utf-8")

    def broken(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(generator, "_write_machine", broken)
    with pytest.raises(OSError):
        generate_machine_templates("my_machine.cfg", confirm_override=True, **kwargs)
    assert (configs / "machine.hal").read_text() == "# the working one\n"
    assert (configs.parent / "configs.previous" / "machine.hal").read_text() == "# the working one\n"

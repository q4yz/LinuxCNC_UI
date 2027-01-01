"""Velocity extrusion on the HAL side (core.velocity_extrusion): the ratio,
the path speed and the move type reach the extruder component, a program
must run, an abort resets the ratio, and a shared output pin is linked once."""
from __future__ import annotations

from services.halcompiler import compile_machine_hal, render_webgui_connections
from tests.test_extruder_power_and_cold_guard import PRINTER, _payload
from tests.hal_wires import wires


def test_the_extruder_component_gets_the_ratio_speed_and_move_type():
    hal = compile_machine_hal(_payload(PRINTER)).splitlines()
    comp = "extruder-heater_extruder"
    assert f"net ve-ratio motion.analog-out-00 => {comp}.ve-ratio" in wires(hal)
    for axis in ("x", "y", "z"):  # the real speed, measured from the commanded position
        assert any(l.startswith("net ") and f"axis.{axis}.pos-cmd" in l and f"{comp}.pos-{axis}" in l
                   for l in hal) or f"{comp}.pos-{axis}" in " ".join(l for l in hal if l.startswith("net "))
    assert not any("motion.current-vel" in l for l in hal)
    assert f"net ve-motion-type motion.motion-type => {comp}.motion-type" in wires(hal)
    webgui = render_webgui_connections(_payload(PRINTER)).splitlines()
    assert f"net ve-program-running halui.program.is-running => {comp}.program-running" in wires(webgui)


def test_motion_type_is_linked_once_with_a_probe():
    """A pin is on one signal only: the probe gate joins velocity extrusion's."""
    hal = compile_machine_hal(_payload(PRINTER + "\n[probe]\npin: PG15\n")).splitlines()
    writers = [l for l in hal if l.startswith("net ") and len(l.split()) > 2 and l.split()[2] == "motion.motion-type"]
    assert len(writers) == 1
    readers = writers[0].split("=>")[1].split()
    assert "probe-mtype.in" in readers and any(r.endswith(".motion-type") for r in readers)


def test_an_abort_resets_the_ratio():
    from pathlib import Path

    from services.machinetemplates.ini_template_generator import render_ini_template

    ini = render_ini_template("m", []).splitlines()
    assert "ON_ABORT_COMMAND = O <on_abort> call" in ini
    on_abort = (Path(__file__).resolve().parents[3] / "machine_config" / "m_codes" / "on_abort.ngc").read_text()
    assert "o<on_abort> sub" in on_abort and "M68 E0 Q0" in on_abort


def test_uploads_are_converted_for_it_on_such_a_machine():
    from domain_file_services.ProgramFileService import ProgramFileService

    assert ProgramFileService._velocity_extrusion(_payload(PRINTER)) is True
    assert ProgramFileService._velocity_extrusion(None) is False


def test_the_extruder_knows_the_machine_is_on():
    """machine-enabled gates velocity extrusion: unconnected it stayed FALSE
    and every printing move extruded nothing (found live on a Benchy)."""
    hal = compile_machine_hal(_payload(PRINTER)).splitlines()
    assert any(l.startswith("net ") and "motion.motion-enabled" in l
               for l in hal), "motion.motion-enabled is netted"
    assert any(l.startswith("net ") and l.endswith("extruder-heater_extruder.machine-enabled")
               or "extruder-heater_extruder.machine-enabled" in l.split("=>")[-1] for l in hal if l.startswith("net "))


def test_every_velocity_extrusion_gate_input_is_connected():
    """All inputs the extrusion gate reads come from somewhere (machine.hal or
    webgui_connections.hal) - an unconnected one silently stops extrusion."""
    payload = _payload(PRINTER)
    text = compile_machine_hal(payload) + "\n" + render_webgui_connections(payload)
    readers = {pin for l in text.splitlines() if l.startswith("net ") and "=>" in l for pin in l.split("=>")[1].split()}
    for pin in ("machine-enabled", "program-running", "motion-type", "pos-x", "pos-y", "pos-z", "ve-ratio"):
        assert f"extruder-heater_extruder.{pin}" in readers, pin


def test_motion_enabled_is_linked_once_with_input_shapers():
    from tests.test_jointshape import SHAPER, _payload as shaper_payload

    hal = compile_machine_hal(shaper_payload(SHAPER)).splitlines()
    writers = [l for l in hal if l.startswith("net ") and len(l.split()) > 2 and l.split()[2] == "motion.motion-enabled"]
    assert len(writers) == 1



def test_with_a_bed_mesh_the_position_pins_are_shared():
    """The bed mesh reads axis.x / y.pos-cmd too: each linked once."""
    hal = compile_machine_hal(_payload(PRINTER + "\n[probe]\npin: PG15\n\n[bed_mesh]\nmesh_min: 10, 10\nmesh_max: 190, 190\n")).splitlines()
    for pin in ("axis.x.pos-cmd", "axis.y.pos-cmd"):
        writers = [l for l in hal if l.startswith("net ") and len(l.split()) > 2 and l.split()[2] == pin]
        assert len(writers) == 1, pin
    joined = " ".join(l for l in hal if l.startswith("net "))
    assert "extruder-heater_extruder.pos-x" in joined and "bed-mesh.x" in joined

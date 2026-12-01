"""Velocity extrusion on the HAL side (core.velocity_extrusion): the ratio,
the path speed and the move type reach the extruder component, a program
must run, an abort resets the ratio, and a shared output pin is linked once."""
from __future__ import annotations

from services.halcompiler import compile_machine_hal, render_webgui_connections
from tests.test_extruder_power_and_cold_guard import PRINTER, _payload


def test_the_extruder_component_gets_the_ratio_speed_and_move_type():
    hal = compile_machine_hal(_payload(PRINTER)).splitlines()
    comp = "extruder-heater_extruder"
    assert f"net ve-ratio motion.analog-out-00 => {comp}.ve-ratio" in hal
    assert f"net ve-path-vel motion.current-vel => {comp}.path-vel" in hal
    assert f"net ve-motion-type motion.motion-type => {comp}.motion-type" in hal
    webgui = render_webgui_connections(_payload(PRINTER)).splitlines()
    assert f"net ve-program-running halui.program.is-running => {comp}.program-running" in webgui


def test_motion_type_is_linked_once_with_a_probe():
    """A pin is on one signal only: the probe gate joins velocity extrusion's."""
    hal = compile_machine_hal(_payload(PRINTER + "\n[probe]\npin: PG15\n")).splitlines()
    writers = [l for l in hal if l.startswith("net ") and len(l.split()) > 2 and l.split()[2] == "motion.motion-type"]
    assert len(writers) == 1
    assert any(l.startswith("net ve-motion-type =>") or l.startswith("net probe-motion-type =>") for l in hal)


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

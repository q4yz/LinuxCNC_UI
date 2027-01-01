"""``get_signal`` and the listed signals (``halcompiler/signals.py``)."""
from __future__ import annotations

import pytest

from services.halcompiler.netlist import Logic, SignalDef, get_signal, new_netlist
from services.halcompiler.signals import AMS_PAUSE, ESTOP_FAULTS


def test_the_name_and_the_constant_are_the_same_signal(hal_netlist):
    get_signal("ams-pause").write("a.out")
    AMS_PAUSE.write("b.out").read("halui.program.pause")
    gates = hal_netlist.resolve()
    assert gates.loadrt == ["loadrt or2 names=ams-pause-or"]
    assert [(a.func, a.order) for a in gates.addf] == [("ams-pause-or", 3)]
    assert gates.nets == [
        "net ams-pause ams-pause-or.out => halui.program.pause",
        "net a-out a.out => ams-pause-or.in0",
        "net b-out b.out => ams-pause-or.in1",
    ]


def test_no_writer_is_nothing_and_one_writer_is_a_direct_net(hal_netlist):
    AMS_PAUSE.read("halui.program.pause")
    get_signal("heater-fault").write("heater.fault")
    ESTOP_FAULTS.write(get_signal("heater-fault")).read("estop-latch.0.fault-in")
    gates = hal_netlist.resolve()
    assert gates.loadrt == []
    assert gates.nets == ["net heater-fault heater.fault => estop-latch.0.fault-in"]


def test_a_single_pin_writer_keeps_the_listed_name(hal_netlist):
    AMS_PAUSE.write("a.out").read("halui.program.pause")
    assert hal_netlist.resolve().nets == ["net ams-pause a.out => halui.program.pause"]


def test_the_same_source_twice_is_one_writer(hal_netlist):
    fault = get_signal("heater-fault").write("heater.fault")
    ESTOP_FAULTS.write(fault, "heater.fault").read("estop-latch.0.fault-in")
    gates = hal_netlist.resolve()
    assert gates.loadrt == []
    assert gates.nets == ["net heater-fault heater.fault => estop-latch.0.fault-in"]


def test_a_new_listed_signal_needs_one_line(hal_netlist, monkeypatch):
    monkeypatch.setattr("services.halcompiler.netlist._DEFINED", {})
    SignalDef("allowed", Logic.AND, gate="allowed-and")
    get_signal("allowed").write("a.ok", "b.ok", "c.ok").read("motion.enable")
    gates = hal_netlist.resolve()
    assert gates.loadrt == ["loadrt and2 names=allowed-and", "loadrt and2 names=allowed-and-2"]
    assert "net allowed-and-out-1 allowed-and.out => allowed-and-2.in0" in gates.nets
    assert "net allowed allowed-and-2.out => motion.enable" in gates.nets


def test_a_second_writer_of_an_unlisted_signal_is_an_error(hal_netlist):
    get_signal("x").write("a.out").write("b.out")
    with pytest.raises(ValueError, match="'x' has more than one writer: a.out, b.out"):
        hal_netlist.resolve()


def test_a_reader_pin_on_two_signals_is_an_error(hal_netlist):
    get_signal("x").read("c.in")
    get_signal("y").read("c.in")
    with pytest.raises(ValueError, match="'c.in' is on two signals: 'x' and 'y'"):
        hal_netlist.resolve()


def test_an_output_pin_is_on_one_signal(hal_netlist):
    get_signal("first").write("motion.motion-type").read("a.in")
    get_signal("second").write("motion.motion-type").read("b.in")
    get_signal("second").read("c.in")
    assert hal_netlist.resolve().nets == ["net first motion.motion-type => a.in b.in c.in"]


def test_a_component_goes_between_two_pins(hal_netlist):
    get_signal("cmd").write("joint.2.cmd").read("driver.cmd")
    get_signal("fb").write("driver.fb").read("joint.2.fb", "other.in")
    hal_netlist.insert_after("joint.2.cmd", "-x", "o.in", "o.out")
    hal_netlist.insert_before("joint.2.fb", "-raw", "o.fb-in", "o.fb-out")
    assert hal_netlist.resolve().nets == [
        "net cmd joint.2.cmd => o.in",
        "net fb o.fb-out => joint.2.fb other.in",
        "net cmd-x o.out => driver.cmd",
        "net fb-raw driver.fb => o.fb-in",
    ]
    with pytest.raises(ValueError, match="joint.9.cmd"):
        hal_netlist.insert_after("joint.9.cmd", "-x", "o.in", "o.out")


def test_every_compile_starts_empty():
    with new_netlist():
        AMS_PAUSE.write("a.out")
    with new_netlist() as second:
        assert second.resolve().nets == []

"""EstopHalMapper — the optional physical chain half of
`.agent/component/estop.md` § 3.

The UI half — `webgui.estop` -> `halui.estop.activate` — no longer
lives here at all; it's a plain passthrough net in
`webgui_connections.hal` via `EstopWebguiMapper` (see
`test_estop_webgui_mapper.py`), since `StateService.activate_estop()`
(`machine/services/machine/StateService.py`) now generates its own pulse
(assert, hold briefly, reset) instead of relying on a HAL-side
`oneshot`. This file covers only the physical chain, grounded in the
real reference machine, `machine_config/example/PrintNC-WEBGUI/
Machine.hal` (lines 41-57).
"""

from __future__ import annotations

from models.machineconfig.HalFragmentModels import PinRole
from services.halcompiler.components.EstopHalMapper import EstopHalMapper

from tests import typed_records as typed
from tests.hal_wires import mapped, wires


def _estop_fragment(estop, mcus_by_id):
    """The mapper takes typed records; the fixtures stay readable dicts."""
    return mapped(EstopHalMapper.to_fragment, typed.estop(estop), typed.mcus_by_id(mcus_by_id))


_PARPORT_MCU = {"mcu": {"id": "mcu", "connection": "parallelport"}}
_REMORA_MCU = {"mcu": {"id": "mcu", "connection": "remora-spi"}}


def test_no_physical_pins_means_an_entirely_empty_fragment():
    """The empty-[estop] / UI-only case — this mapper contributes
    nothing to `machine.hal` at all once the UI half moved out."""
    fragment = _estop_fragment({}, {})
    assert fragment.loadrt == []
    assert fragment.addf == []
    assert fragment.setp == []
    assert wires(fragment) == []
    assert fragment.requests == []


def test_no_physical_pins_means_no_requests_and_no_latch():
    fragment = _estop_fragment({"fault_pin": None, "out_pin": None}, _PARPORT_MCU)
    assert fragment.requests == []
    assert not any("estop_latch" in line for line in fragment.loadrt)


def test_fault_pin_on_a_class_a_mcu_gets_the_full_latch_chain():
    """Matches the real reference machine's wiring exactly."""
    fragment = _estop_fragment({"fault_pin": "10"}, _PARPORT_MCU)

    assert "loadrt estop_latch" in fragment.loadrt
    assert fragment.addf[-1].func == "estop-latch.0"
    assert fragment.addf[-1].thread == "servo-thread"
    assert "net estop-fault => estop-latch.0.fault-in" in wires(fragment)
    assert "net estop-reset <= iocontrol.0.user-request-enable" in wires(fragment)
    assert "net estop-reset => estop-latch.0.reset" in wires(fragment)
    assert "net estop-ext <= estop-latch.0.ok-out" in wires(fragment)
    assert "net estop-ext => iocontrol.0.emc-enable-in" in wires(fragment)

    [request] = fragment.requests
    assert request.signal == "estop-fault"
    assert request.role is PinRole.DIGITAL_IN
    assert request.pin.pin_id == "10"
    assert request.owner == "estop"


def test_out_pin_on_a_class_a_mcu_mirrors_the_enable_state():
    fragment = _estop_fragment({"out_pin": "14"}, _PARPORT_MCU)

    assert "net estop-out <= iocontrol.0.user-enable-out" in wires(fragment)
    [request] = fragment.requests
    assert request.signal == "estop-out"
    assert request.role is PinRole.DIGITAL_OUT
    assert request.pin.pin_id == "14"


def test_fault_pin_and_out_pin_are_independent():
    """Declaring one does not require or imply the other."""
    fault_only = _estop_fragment({"fault_pin": "10"}, _PARPORT_MCU)
    assert not any("user-enable-out" in n for n in wires(fault_only))

    out_only = _estop_fragment({"out_pin": "14"}, _PARPORT_MCU)
    assert not any("estop_latch" in line for line in out_only.loadrt)
    assert not any("fault-in" in n for n in wires(out_only))


def test_class_b_mcu_gets_the_physical_pin_routed_but_not_the_iocontrol_chain():
    """RemoraRouterMapper's own `base_fragment()` already nets
    `iocontrol.0.user-enable-out`/`user-request-enable`/
    `emc-enable-in` for its SPI link-health chain — wiring
    `estop_latch` on top of the same pins would double-drive them.
    The physical pin still routes (a real `config.txt` module), only
    the core iocontrol linkage is skipped — the output joins the board's
    own `user-enable-out` signal instead (one HAL pin, one signal)."""
    fragment = _estop_fragment(
        {"fault_pin": "PG6", "out_pin": "PG7"}, _REMORA_MCU
    )

    assert not any("estop_latch" in line for line in fragment.loadrt)
    assert not any("iocontrol" in n for n in wires(fragment))
    assert not any("estop-latch" in n for n in wires(fragment))

    signals = {r.signal: r for r in fragment.requests}
    assert signals["estop-fault"].role is PinRole.DIGITAL_IN
    assert signals["user-enable-out"].role is PinRole.DIGITAL_OUT


def test_gating_is_per_pin_not_per_machine():
    """A machine could (unusually) route fault_pin through a
    class-B MCU while out_pin sits on a class-A one — each pin's own
    target MCU decides, not some machine-wide default."""
    mcus = {
        "remora": {"id": "remora", "connection": "remora-spi"},
        "par0": {"id": "par0", "connection": "parallelport"},
    }
    fragment = _estop_fragment(
        {"fault_pin": "remora:PG6", "out_pin": "par0:14"}, mcus
    )
    assert not any("emc-enable-in" in n for n in wires(fragment))
    assert "net estop-out <= iocontrol.0.user-enable-out" in wires(fragment)


def test_unknown_mcu_id_is_treated_as_not_owning_iocontrol():
    """A pin naming an undeclared MCU is a validator concern
    (E_UNKNOWN_MCU) — this mapper trusts a validated payload and
    simply doesn't find a POSITION-class match, so it wires the
    iocontrol chain (the class-A-shaped default) rather than raising."""
    fragment = _estop_fragment({"out_pin": "ghost:14"}, {})
    assert "net estop-out <= iocontrol.0.user-enable-out" in wires(fragment)

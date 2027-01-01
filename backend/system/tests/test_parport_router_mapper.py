"""ParportRouterMapper — `.agent/component/mcu_parallelport.md` § 3-4."""

from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import PinRequest, PinRole
from services.halcompiler.mcus.ParportRouterMapper import ParportRouterMapper

from tests import typed_records as typed
from tests.hal_wires import mapped, wires


def _base_fragment(mcu):
    """The router takes a typed RouterMcu; the fixtures stay readable dicts."""
    return mapped(ParportRouterMapper.base_fragment, typed.router_mcu(mcu, 'parallelport'))



def _request(signal: str, role: PinRole, pin_string: str, owner: str = "x") -> PinRequest:
    return PinRequest(signal=signal, role=role, pin=PinStringMapper.from_string(pin_string), owner=owner)


def test_base_fragment_uses_the_declared_interface():
    mcu = {"id": "mcu", "interface": "0x378"}
    fragment = _base_fragment(mcu)

    assert 'loadrt hal_parport cfg="0x378 out"' in fragment.loadrt
    assert "setp parport.0.reset-time 2500" in fragment.setp


def test_base_fragment_falls_back_to_documented_defaults():
    fragment = _base_fragment({"id": "mcu"})
    assert 'loadrt hal_parport cfg="0 out"' in fragment.loadrt
    assert "setp parport.0.reset-time 2500" in fragment.setp


def test_base_fragment_ignores_the_dead_parameters_shape():
    """No real `.cfg` ever populates `mcus[].parameters` — reading it
    would silently ignore a declared `interface` instead of using it."""
    mcu = {"id": "mcu", "interface": "0x378", "parameters": {"address": "9"}}
    fragment = _base_fragment(mcu)
    assert 'loadrt hal_parport cfg="0x378 out"' in fragment.loadrt


def test_base_fragment_addf_order_is_read_write_reset():
    fragment = _base_fragment({"id": "mcu"})
    order = [a.func for a in sorted(fragment.addf, key=lambda a: a.order)]
    assert order == ["parport.0.read", "parport.0.write", "parport.0.reset"]


def test_step_gets_reset_flag_dir_and_enable_do_not():
    requests = [
        _request("s-step", PinRole.STEP, "02"),
        _request("s-dir", PinRole.DIR, "03"),
        _request("s-enable", PinRole.ENABLE, "14"),
    ]
    fragment = mapped(ParportRouterMapper.route, requests)

    assert "setp parport.0.pin-02-out-reset 1" in fragment.setp
    assert not any("pin-03-out-reset" in s for s in fragment.setp)
    assert not any("pin-14-out-reset" in s for s in fragment.setp)


def test_invert_flag_is_carried_through_to_out_invert():
    # Non-DIR outputs keep using parport's own inversion.
    fragment = mapped(ParportRouterMapper.route, [_request("s-en", PinRole.ENABLE, "!17")])
    assert "setp parport.0.pin-17-out-invert 1" in fragment.setp

    fragment = mapped(ParportRouterMapper.route, [_request("s-en", PinRole.ENABLE, "16")])
    assert "setp parport.0.pin-16-out-invert 0" in fragment.setp


def test_inverted_dir_pin_is_not_inverted_in_hal():
    """A DIR pin's ``!`` becomes a negative ``[JOINT_N]SCALE`` in
    machine.ini instead — one mechanism for every board."""
    fragment = mapped(ParportRouterMapper.route, [_request("s-dir", PinRole.DIR, "!03")])
    assert "setp parport.0.pin-03-out-invert 0" in fragment.setp


def test_output_roles_get_a_consumer_net():
    fragment = mapped(ParportRouterMapper.route, [_request("s-step", PinRole.STEP, "08")])
    assert "net s-step => parport.0.pin-08-out" in wires(fragment)


def test_endstop_picks_in_or_in_not_by_invert_never_a_setp():
    plain = mapped(ParportRouterMapper.route, [_request("home", PinRole.ENDSTOP, "12")])
    assert "net home <= parport.0.pin-12-in" in wires(plain)
    assert not plain.setp

    inverted = mapped(ParportRouterMapper.route, [_request("home", PinRole.ENDSTOP, "!13")])
    assert "net home <= parport.0.pin-13-in-not" in wires(inverted)
    assert not inverted.setp


def test_digital_out_is_routed_like_any_other_output_role():
    """The E-stop's `out_pin` — a plain output, no `-out-reset` (that's
    STEP-only)."""
    fragment = mapped(ParportRouterMapper.route, [_request("estop-out", PinRole.DIGITAL_OUT, "14")])
    assert "net estop-out => parport.0.pin-14-out" in wires(fragment)
    assert not any("pin-14-out-reset" in s for s in fragment.setp)
    assert "setp parport.0.pin-14-out-invert 0" in fragment.setp


def test_digital_in_picks_in_or_in_not_by_invert_never_a_setp():
    """Mechanically identical to ENDSTOP — the E-stop's `fault_pin`
    uses the same `-in`/`-in-not` selection."""
    plain = mapped(ParportRouterMapper.route, [_request("estop-fault", PinRole.DIGITAL_IN, "10")])
    assert "net estop-fault <= parport.0.pin-10-in" in wires(plain)
    assert not plain.setp

    inverted = mapped(ParportRouterMapper.route, [_request("estop-fault", PinRole.DIGITAL_IN, "!10")])
    assert "net estop-fault <= parport.0.pin-10-in-not" in wires(inverted)


def test_pin_ids_are_zero_padded_to_two_digits():
    fragment = mapped(ParportRouterMapper.route, [_request("s-step", PinRole.STEP, "2")])
    assert "net s-step => parport.0.pin-02-out" in wires(fragment)


def test_non_numeric_pin_ids_pass_through_unpadded():
    """A parport router should never see one, but must not corrupt it either."""
    fragment = mapped(ParportRouterMapper.route, [_request("s-step", PinRole.STEP, "PF13")])
    assert "net s-step => parport.0.pin-PF13-out" in wires(fragment)

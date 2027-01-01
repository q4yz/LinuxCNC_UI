"""RemoraRouterMapper — `.agent/component/mcu_spi_remora.md` § 3-4."""

from __future__ import annotations

from mappers.machineconfig import PinStringMapper
from models.machineconfig.HalFragmentModels import PinRequest, PinRole
from services.halcompiler.mcus.RemoraRouterMapper import RemoraRouterMapper

from tests import typed_records as typed
from tests.hal_wires import mapped, wires


def _base_fragment(mcu):
    """The router takes a typed RouterMcu; the fixtures stay readable dicts."""
    return mapped(RemoraRouterMapper.base_fragment, typed.router_mcu(mcu, 'remora-spi'))


def _config_sync_line(mcu, config_file):
    return RemoraRouterMapper.config_sync_line(typed.mcu(mcu), config_file)


def _config_sync_script(mcu, config_file):
    return RemoraRouterMapper.config_sync_script(typed.mcu(mcu), config_file)



def _request(
    signal: str,
    role: PinRole,
    pin_string: str,
    owner: str = "endstop_x",
    sensor_type: str | None = None,
) -> PinRequest:
    return PinRequest(
        signal=signal,
        role=role,
        pin=PinStringMapper.from_string(pin_string),
        owner=owner,
        sensor_type=sensor_type,
    )


def test_base_fragment_loads_the_spi_component_with_the_configured_divider():
    fragment = _base_fragment({"id": "mcu", "spi_clk_div": 32})
    assert "loadrt remora-spi SPI_clk_div=32" in fragment.loadrt


def test_base_fragment_falls_back_to_the_documented_default_divider():
    fragment = _base_fragment({"id": "mcu"})
    assert "loadrt remora-spi SPI_clk_div=64" in fragment.loadrt


def test_lpc_chip_loads_the_lpc_component_with_no_arguments():
    fragment = _base_fragment({"id": "mcu", "chip": "lpc17xx"})
    assert fragment.loadrt == ["loadrt remora_lpc"]


def test_base_fragment_wires_the_spi_estop_watchdog_chain():
    fragment = _base_fragment({"id": "mcu"})
    assert "net user-enable-out <= iocontrol.0.user-enable-out => remora.SPI-enable" in wires(fragment)
    assert "net user-request-enable <= iocontrol.0.user-request-enable => remora.SPI-reset" in wires(fragment)
    assert "net remora-status <= remora.SPI-status => iocontrol.0.emc-enable-in" in wires(fragment)


def test_base_fragment_addf_order_sandwiches_motion_at_order_one():
    """`remora.read`(0) -> motion(1, from MotionSystemHalMapper) ->
    `remora.update-freq`/`remora.write`(3, after the tier-2 components that
    work on motion's output) — the order of the real `ender3.hal`."""
    fragment = _base_fragment({"id": "mcu"})
    by_func = {a.func: a.order for a in fragment.addf}
    assert by_func["remora.read"] == 0
    assert by_func["remora.update-freq"] == 3
    assert by_func["remora.write"] == 3
    assert all(a.thread == "servo-thread" for a in fragment.addf)


def test_base_fragment_with_no_board_reset_pin_emits_no_firmware_module():
    fragment = _base_fragment({"id": "mcu"})
    assert fragment.firmware_modules == []


def test_base_fragment_emits_the_reset_pin_module_when_declared():
    """Module shape verified against the real, working
    `machine_config/example/ender3/config.txt` — its very first
    module, before any joint or driver."""
    fragment = _base_fragment({"id": "mcu", "board_reset_pin": "PC15"})
    assert len(fragment.firmware_modules) == 1
    request = fragment.firmware_modules[0]
    assert request.mcu_id == "mcu"
    assert request.module == {
        "Name": "reset_pin",
        "Thread": "Servo",
        "Type": "Reset Pin",
        "Comment": "Reset pin",
        "Pin": "PC_15",
    }


def test_base_fragment_reset_pin_mcu_id_falls_back_to_the_mcu_record_id():
    fragment = _base_fragment({"id": "board_a", "board_reset_pin": "PC15"})
    assert fragment.firmware_modules[0].mcu_id == "board_a"


def test_endstop_requests_get_zero_padded_input_indices_in_order():
    requests = [
        _request("endstop_x-sw", PinRole.ENDSTOP, "PC0"),
        _request("endstop_y-sw", PinRole.ENDSTOP, "PC1", owner="endstop_y"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net endstop_x-sw remora.input.00" in wires(fragment)
    assert "net endstop_y-sw remora.input.01" in wires(fragment)


def test_endstop_firmware_module_carries_pullup_as_a_pin_flag():
    """Module shape verified against the real, working
    `machine_config/example/ender3/config.txt` — `"Type": "Digital
    Pin"` (with the space, not "DigitalPin"), a `"Name"` field, and
    the pin underscore-formatted."""
    fragment = mapped(RemoraRouterMapper.route, [_request("endstop_x-sw", PinRole.ENDSTOP, "^PC0")])
    module = fragment.firmware_modules[0].module
    assert module == {
        "Name": "endstop_endstop_x",
        "Thread": "Servo",
        "Type": "Digital Pin",
        "Comment": "endstop_x",
        "Pin": "PC_0",
        "Mode": "Input",
        "Data Bit": 0,
        "Modifier": "Pull Up",
    }


def test_endstop_pull_down_and_no_pull():
    """`~` is the module's "Pull Down" modifier; a bare pin gets none."""
    down = mapped(RemoraRouterMapper.route, [_request("endstop_x-sw", PinRole.ENDSTOP, "~PC0")])
    assert down.firmware_modules[0].module["Pin"] == "PC_0"
    assert down.firmware_modules[0].module["Modifier"] == "Pull Down"
    bare = mapped(RemoraRouterMapper.route, [_request("endstop_x-sw", PinRole.ENDSTOP, "PC0")])
    assert "Modifier" not in bare.firmware_modules[0].module


def test_endstop_firmware_pin_never_carries_a_klipper_prefix():
    """The firmware's STM32 pin parser rejects ``^`` / ``!`` on a "Digital
    Pin"'s ``Pin`` string: the module runs on an unconfigured pin and the
    board hard faults at start (seen on a Manta M8P: ``^PF_4``, a boot
    loop with no SPI upload). Pull-up is the ``Modifier`` key, inversion
    is done HAL-side (see the `.not` tests below)."""
    fragment = mapped(RemoraRouterMapper.route, [_request("endstop_x-sw", PinRole.ENDSTOP, "^!PC0")])
    module = fragment.firmware_modules[0].module
    assert module["Pin"] == "PC_0"
    assert module["Modifier"] == "Pull Up"


def test_inverted_endstop_nets_the_remora_not_twin():
    """`endstop_pin: !PG6` — the driver's own inverted
    `remora.input.NN.not` pin carries the inversion."""
    fragment = mapped(RemoraRouterMapper.route, [_request("endstop_x_min-sw", PinRole.ENDSTOP, "!PG6")])
    assert wires(fragment) == ["net endstop_x_min-sw remora.input.00.not"]


def test_inverted_digital_in_nets_the_remora_not_twin_and_keeps_its_index():
    requests = [
        _request("endstop_x-sw", PinRole.ENDSTOP, "PC0"),
        _request("estop-fault", PinRole.DIGITAL_IN, "^!PC1", owner="estop"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net endstop_x-sw remora.input.00" in wires(fragment)
    assert "net estop-fault remora.input.01.not" in wires(fragment)
    assert fragment.firmware_modules[1].module["Data Bit"] == 1


def test_motion_roles_are_ignored():
    """STEP/DIR never reach a Remora router — class B has no HAL step/dir
    pin to route (the board owns the pulses)."""
    fragment = mapped(RemoraRouterMapper.route, [_request("s-step", PinRole.STEP, "PF13")])
    assert wires(fragment) == []
    assert fragment.firmware_modules == []


def test_analog_out_requests_get_sequential_sp_channels():
    requests = [
        _request("heater_bed-heater-SP", PinRole.ANALOG_OUT, "PB7", owner="heater_bed"),
        _request("heater_extruder-heater-SP", PinRole.ANALOG_OUT, "PE3", owner="heater_extruder"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net heater_bed-heater-SP => remora.SP.0" in wires(fragment)
    assert "net heater_extruder-heater-SP => remora.SP.1" in wires(fragment)


def test_analog_out_requests_get_a_pwm_firmware_module():
    """Module shape verified against the real, working
    `machine_config/example/ender3/config.txt`'s `pwm_extruder` /
    `pwm_heater_bed` entries."""
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("heater_bed-heater-SP", PinRole.ANALOG_OUT, "PB7", owner="heater_bed")]
    )
    assert fragment.firmware_modules[0].module == {
        "Name": "pwm_heater_bed",
        "Thread": "Servo",
        "Type": "PWM",
        "Comment": "heater_bed",
        "SP[i]": 0,
        "PWM Pin": "PB_7",
    }


def test_analog_in_with_no_sensor_type_gets_no_firmware_module():
    """An honest gap, not "not yet implemented" — an unrecognised (or
    absent) `sensor_type` has no known thermistor curve, and
    fabricating one would silently misreport real temperatures."""
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed")]
    )
    assert fragment.firmware_modules == []


def test_analog_in_with_an_unrecognised_sensor_type_gets_no_firmware_module():
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed", sensor_type="EPCOS 100K")]
    )
    assert fragment.firmware_modules == []


def test_analog_in_with_a_known_sensor_type_gets_a_temperature_module():
    """Module shape (and the `beta`/`r0`/`t0` curve for "Generic 3950")
    verified against the real, working `machine_config/example/
    ender3/config.txt`'s `temp_extruder`/`temp_bed` modules."""
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed", sensor_type="Generic 3950")]
    )
    assert fragment.firmware_modules[0].module == {
        "Name": "temp_bed",
        "Thread": "Servo",
        "Type": "Temperature",
        "Comment": "bed",
        "PV[i]": 0,
        "Sensor": "Thermistor",
        "Thermistor": {
            "Pin": "PA_0",
            "beta": 3950,
            "r0": 100000,
            "t0": 25,
        },
    }


def test_analog_in_sensor_type_lookup_is_case_insensitive():
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed", sensor_type="GENERIC 3950")]
    )
    assert fragment.firmware_modules[0].module["Sensor"] == "Thermistor"


def test_analog_in_pv_index_still_advances_with_or_without_a_curve():
    requests = [
        _request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed", sensor_type="Generic 3950"),
        _request("extruder-PV", PinRole.ANALOG_IN, "PA1", owner="extruder"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net bed-PV <= remora.PV.0" in wires(fragment)
    assert "net extruder-PV <= remora.PV.1" in wires(fragment)
    assert fragment.firmware_modules[0].module["PV[i]"] == 0
    assert len(fragment.firmware_modules) == 1  # extruder has no known curve


def test_analog_in_requests_get_sequential_pv_channels():
    requests = [
        _request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed"),
        _request("extruder-PV", PinRole.ANALOG_IN, "PA1", owner="extruder"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net bed-PV <= remora.PV.0" in wires(fragment)
    assert "net extruder-PV <= remora.PV.1" in wires(fragment)


def test_digital_in_request_gets_a_digital_pin_module_named_distinctly_from_endstop():
    """Mechanically identical to ENDSTOP — same `remora.input.NN`,
    same "Digital Pin"/Input firmware shape — but the module's `Name`
    must not say "endstop_..." for something that isn't one (the
    E-stop's `fault_pin`, routed with `owner="estop"`)."""
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("estop-fault", PinRole.DIGITAL_IN, "PG6", owner="estop")]
    )
    assert "net estop-fault remora.input.00" in wires(fragment)
    assert fragment.firmware_modules[0].module == {
        "Name": "digital_in_estop",
        "Thread": "Servo",
        "Type": "Digital Pin",
        "Comment": "estop",
        "Pin": "PG_6",
        "Mode": "Input",
        "Data Bit": 0,
    }


def test_endstop_and_digital_in_share_one_input_bit_space():
    """Both roles write into the same `remora.input.NN` array on the
    real board — they must not each start their own counter at 0 and
    collide on `Data Bit`."""
    requests = [
        _request("endstop_x-sw", PinRole.ENDSTOP, "PC0", owner="endstop_x"),
        _request("estop-fault", PinRole.DIGITAL_IN, "PG6", owner="estop"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net endstop_x-sw remora.input.00" in wires(fragment)
    assert "net estop-fault remora.input.01" in wires(fragment)
    data_bits = {m.module["Data Bit"] for m in fragment.firmware_modules}
    assert data_bits == {0, 1}


def test_digital_out_routes_to_an_output_bit_with_a_safe_state():
    """Shape of the Remora-m8p fork's verified output sample (BTT_EBB42):
    Mode Output, its own Data Bit space, Safe State always Low."""
    fragment = mapped(
        RemoraRouterMapper.route,
        [_request("user-enable-out", PinRole.DIGITAL_OUT, "PG7", owner="estop")]
    )
    assert wires(fragment) == ["net user-enable-out => remora.output.00"]
    assert [r.module for r in fragment.firmware_modules] == [{
        "Name": "digital_out_estop",
        "Thread": "Servo",
        "Type": "Digital Pin",
        "Comment": "estop",
        "Pin": "PG_7",
        "Mode": "Output",
        "Data Bit": 0,
        "Safe State": "Low",
    }]


def test_an_inverted_output_is_inverted_in_the_firmware_but_still_safe_low():
    # Safe State is the physical level (the firmware does not invert it),
    # and always Low: the machine must be safe at Low.
    fragment = mapped(RemoraRouterMapper.route, [_request("out", PinRole.DIGITAL_OUT, "!PG7", owner="lamp")])
    module = fragment.firmware_modules[0].module
    assert (module["Safe State"], module["Invert"]) == ("Low", "True")


def test_outputs_and_inputs_count_their_bits_separately():
    fragment = mapped(RemoraRouterMapper.route, [
        _request("endstop-x", PinRole.ENDSTOP, "PG6"),
        _request("out-a", PinRole.DIGITAL_OUT, "PG7", owner="a"),
        _request("out-b", PinRole.DIGITAL_OUT, "PG8", owner="b"),
    ])
    assert "net out-b => remora.output.01" in wires(fragment)
    bits = {m.module["Name"]: m.module["Data Bit"] for m in fragment.firmware_modules}
    assert bits == {"endstop_endstop_x": 0, "digital_out_a": 0, "digital_out_b": 1}


def test_endstop_and_analog_indices_do_not_collide():
    """Real ender3-shaped machine: endstops and heaters share one MCU.

    Each role must count its own index — an ANALOG_OUT request sitting
    between two ENDSTOP requests must not burn an endstop-input slot,
    and vice versa.
    """
    requests = [
        _request("endstop_x-sw", PinRole.ENDSTOP, "PC0", owner="endstop_x"),
        _request("heater_bed-heater-SP", PinRole.ANALOG_OUT, "PB7", owner="heater_bed"),
        _request("endstop_y-sw", PinRole.ENDSTOP, "PC1", owner="endstop_y"),
        _request("bed-PV", PinRole.ANALOG_IN, "PA0", owner="bed"),
    ]
    fragment = mapped(RemoraRouterMapper.route, requests)
    assert "net endstop_x-sw remora.input.00" in wires(fragment)
    assert "net endstop_y-sw remora.input.01" in wires(fragment)
    assert "net heater_bed-heater-SP => remora.SP.0" in wires(fragment)
    assert "net bed-PV <= remora.PV.0" in wires(fragment)
    # 2 endstops (Digital Pin) + 1 heater (PWM) — no module for the
    # ANALOG_IN request (no Temperature module yet, see above).
    digital_pins = [m for m in fragment.firmware_modules if m.module["Type"] == "Digital Pin"]
    assert {m.module["Data Bit"] for m in digital_pins} == {0, 1}
    assert len(fragment.firmware_modules) == 3


def test_estop_fault_on_this_board_gates_emc_enable_through_a_latch():
    """`[estop] fault_pin` read through the Remora board (e.g. a relay on
    the motor supply): enable needs the SPI link AND no fault, latched
    until the operator resets — and emc-enable-in has exactly one driver."""
    fragment = _base_fragment({"id": "mcu", "_estop_fault": True})

    assert "loadrt estop_latch" in fragment.loadrt
    assert {a.func: a.order for a in fragment.addf}["estop-latch.0"] == 1
    assert "net remora-status <= remora.SPI-status => estop-latch.0.ok-in" in wires(fragment)
    assert "net estop-fault => estop-latch.0.fault-in" in wires(fragment)
    assert (
        "net user-request-enable <= iocontrol.0.user-request-enable => remora.SPI-reset estop-latch.0.reset"
        in wires(fragment)
    )
    assert "net estop-ext <= estop-latch.0.ok-out => iocontrol.0.emc-enable-in" in wires(fragment)
    assert sum("iocontrol.0.emc-enable-in" in net for net in wires(fragment)) == 1


def test_without_an_estop_fault_the_link_drives_emc_enable_directly():
    fragment = _base_fragment({"id": "mcu"})
    assert "loadrt estop_latch" not in fragment.loadrt
    assert not any("estop-latch" in net for net in wires(fragment))


# -- host side of the SPI link (BTT CB1) + config sync ---------------------- #

CB1 = {
    "id": "mcu",
    "connection": "remora-spi",
    "pru_base_freq": 40000,
    "spi_freq": 1000000,
    "spi_cs_pin": "PC10",
    "reset_pin": "PC12",
}


def test_cb1_host_params_reach_the_driver_line():
    fragment = _base_fragment(CB1)
    assert fragment.loadrt == [
        "loadrt remora-spi PRU_base_freq=40000 SPI_freq=1000000 spi_cs_pin=PC10 reset_pin=PC12"
    ]


def test_interface_and_gpio_chips_are_passed_through():
    fragment = _base_fragment(
        {**CB1, "interface": "/dev/spidev1.0", "spi_cs_chip": "/dev/gpiochip0", "reset_chip": "/dev/gpiochip1"}
    )
    line = fragment.loadrt[0]
    assert "spi_dev=/dev/spidev1.0" in line
    assert "spi_cs_chip=/dev/gpiochip0" in line
    assert "reset_chip=/dev/gpiochip1" in line


def test_sync_line_uses_the_same_link_as_the_driver():
    assert _config_sync_line(CB1, "config_mcu.txt") == (
        "loadusr -w remora-upload --sync --spi-cs-pin PC10 -s 1000000 config_mcu.txt"
    )
    assert _config_sync_script(CB1, "config_mcu.txt") is None


def test_sync_line_on_a_raspberry_pi_needs_no_options():
    assert _config_sync_line({"id": "mcu"}, "config_mcu.txt") == (
        "loadusr -w remora-upload --sync config_mcu.txt"
    )


def test_sync_can_be_turned_off_and_never_targets_an_lpc_board():
    assert _config_sync_line({**CB1, "sync_config": False}, "config_mcu.txt") is None
    assert _config_sync_line(
        {"id": "mcu", "chip": "lpc17xx"}, "config_mcu.txt"
    ) is None


def test_sync_falls_back_to_1_mhz_above_it():
    from services.halcompiler.mcus.RemoraRouterMapper import RemoraRouterMapper

    fast = {"id": "mcu", "connection": "remora-spi", "spi_freq": 4000000, "spi_cs_pin": "PC10"}
    # No quotes on the HAL line: halcmd passes them on to sh literally.
    line = _config_sync_line(fast, "config_mcu.txt")
    assert line == "loadusr -w sh sync_config_mcu.sh"
    assert '"' not in line
    script = _config_sync_script(fast, "config_mcu.txt")
    assert "remora-upload --sync --spi-cs-pin PC10 -s 4000000 config_mcu.txt && exit 0" in script
    assert "exec remora-upload --sync --spi-cs-pin PC10 -s 1000000 config_mcu.txt" in script
    slow = {**fast, "spi_freq": 1000000}
    assert _config_sync_line(slow, "config_mcu.txt") == (
        "loadusr -w remora-upload --sync --spi-cs-pin PC10 -s 1000000 config_mcu.txt"
    )
    assert _config_sync_script(slow, "config_mcu.txt") is None


# Macros

Macros live in the `macros/` folder (Config → Macros & NGC; edit them in the editor). Start
them from the **Macros & NGC** card, a macro button, or the console.

| Kind | What it is | Runs |
|------|-----------|------|
| `.ngc` | a LinuxCNC subroutine (`o<name> sub`), called with arguments | machine ON |
| `.py` | **Python**: `run(m)` with loops, conditions, waiting, HAL pins | any time; only `m.mdi()` needs the machine ON |

## Python macros

```python
def run(m):
    m.console("Warming up")
    m.heater("extruder", 210)
    m.hal.set("webgui.enclosure-light", True)
    m.wait_until(lambda: m.temp("extruder") > 200, timeout=300)
    m.mdi("G28")                       # moves go through MDI
    for x in (10, 50, 90):
        m.mdi(f"G0 X{x} F3000")
```

A Python macro runs in **its own process**: **Stop** (on the card) or the **E-stop** ends it at
once — also in an endless loop — and aborts a move it started. A crash only ends the macro.

### What `m` can do

| Call | |
|------|---|
| `m.mdi("G0 X10")` | one MDI line, waits until it finished (`timeout=` s, default 600). The UI's own commands work too: `G28` (homing routine), `SET_LED`, `ACE_FEED`, `T1` with an ACE, ... Needs the machine ON. |
| `m.hal.get("pin")` | a HAL pin's or signal's value |
| `m.hal.set("pin", value)` | set a pin nothing else drives: the UI's `webgui.*` pins, an unconnected input, a signal without a writer (HAL allows one writer per signal) |
| `m.heater("extruder", 210)` | a heater's target (°C), 0 = off |
| `m.temp("extruder")` | a heater / sensor's temperature |
| `m.state()` | `estop`, `on`, `homed`, `position`, `program`, `temperatures` |
| `m.wait_until(fn, timeout=60)` | wait until `fn()` is true |
| `m.wait_pin("pin", True, timeout=60)` | wait until a pin has a value |
| `m.sensor("toolhead_filament")` / `m.wait_sensor(name, True, timeout=60)` | read / wait for an `[input_pin]` |
| `m.pause("message")` | pause the running print (Resume goes on) |
| `m.ams.load(n)` / `unload()` / `change(n)` / `feed_to_sensor(n)` / `buffer(on)` / `feed(n, mm, mm_s)` / `retract(...)` / `state()` | the filament unit, see [AMS](ams.md) (refused in E-stop) |
| `m.sleep(s)` | wait |
| `m.console("text", "info")` / `print(...)` | a line in the console (`info`, `warning`, `error`) |
| `m.args` | the numbers the macro was started with |

A refused call (a soft limit, a pin that cannot be set, the machine off) raises `MacroError`:
catch it to react, or let it end the macro — the console shows why.

### Limits

- **Not real-time.** A macro reacts within 10–50 ms and sets pins *now*, not at a line of a
  running program. Something that must happen at a point in a print belongs in the G-code
  (`M64` / `M62`, an M-code).
- **One macro at a time** (`.ngc` and `.py` together).
- **Who may:** editing macros is for admins (`macros.write`), running them for users
  (`macros.run`); the assistant may not write them. Uploaded programs never run Python — only
  files in `macros/`. There is no sandbox: a macro can do what the backend can, so only admins
  write them.

There are only these two kinds: the old `.macro` format (G-code lines with `{ … }` blocks)
was removed. A list of G-code lines is an `.ngc` subroutine; anything with logic, waiting or
the UI's own commands (`Z_TILT_ADJUST`, `SET_LED`, …) is a `.py` macro (`m.mdi()`). Old
`.macro` files in `macros/` are ignored.

## Motors on an IO board

A motor from `[io_stepper <name>]` ({doc}`../getting-started/config-reference`) is moved from G-code, M-codes
and `.ngc` macros. Its number is `#<_ini[IO_STEPPER]<NAME>>`, with the name in capitals; the AMS slots
are 0 … 3.

| Call | What it does |
| --- | --- |
| `o<io_move> call [motor] [distance] [speed] [stop_mode] [timeout_s]` | move and wait for the end |
| `o<io_move_start> call [motor] [distance] [speed] [stop_mode]` | start the move and go on at once |
| `o<io_move_wait> call [motor] [timeout_s]` | wait for the end of a started move |
| `o<io_move_stop> call [motor]` | stop this motor, on its ramp |

`stop_mode`: 0 runs the whole distance, 1 also stops when the stop sensor turns on, 2 when it turns off.

After every call `#<_io_move_error>` is 0 or 1 and `#<_io_move_error_code>` says why: 1 no such
motor, 2 E-stop or machine off, 3 aborted, 4 IO board link lost or timeout, 5 the motor still runs
another move. After `io_move`, `io_move_wait` and `io_move_stop`, `#<_io_move_moved>` is the length moved and
`#<_io_move_on_sensor>` is 1 when the sensor ended the move. Check the error yourself: the
calls do not stop the program.

A started move runs beside `io_move`, the feed assist and moves of other motors; neither ends the
other. It runs on after the program's end. Abort, E-stop and a lost link stop every motor.

### Example: wind the spool up while the AMS retracts

Press **Customize** on `ams_unload.ngc` ({ref}`own-m-codes`) and add, directly
before the line that retracts the filament (`o<io_move> call …` with `UNLOAD_LENGTH`):

```text
o<io_move_start> call [#<_ini[IO_STEPPER]REWIND>] [#<_ini[AMS]UNLOAD_LENGTH>] [#<_ini[AMS]RETRACT_SPEED>] [0]
```

(own-m-codes)=
## Your own version of an M-code

The shipped M-codes and their `.ngc` files are **defaults**: you can read them, not change them.
If one does not fit your machine, press **Customize** in Config → Macros & NGC → M-Codes. That
copies it to `machine_config/m_codes/user/` and opens it. Updates never touch that folder.

LinuxCNC takes the first file it finds:

1. `machine_config/m_codes/user/` — yours
2. `macros/` (`.ngc` only)
3. `machine_config/m_codes/` — the defaults

- **Back to default** deletes your file; the default is used again.
- A mistake in your file stops the M-code with an error. LinuxCNC does not fall back to the default.
- `.ngc` files are used from the next call. For `M100`–`M199`, restart LinuxCNC after you add or
  delete a file; later edits work at once.
- A load or unload of your own must keep the `M187` lines, they tell the UI which slot is loaded.
- LinuxCNC looks in `nc_files/` before all of these, so a program cannot be named like an M-code
  file there (in a folder it can).
- The heater buttons and `m.heater()` set the heater directly, not through `M104`.

# Troubleshooting

## The UI shows the machine offline

- **LinuxCNC is not running** — the machine backend (port 8000) only answers while it does.
  The console says so.
- **E-stop / CAN fault** — a missing CAN node keeps the machine in E-stop; heaters and fans
  stay off.
- **The machine backend hangs** (port 8000 accepts nothing, `ss -ltn` shows a growing
  Recv-Q) — fixed since the HAL pin list reads `halcmd` through a file. On an older version,
  do **not** kill a hanging `halcmd`: it would leave HAL locked until LinuxCNC restarts. Drain
  its output instead:

  ```bash
  ls -l /proc/<backend-pid>/fd | grep pipe          # the read end of halcmd's output
  timeout 20 cat /proc/<backend-pid>/fd/<fd> > /dev/null
  ```

## "Unknown m code used: M106"

The Marlin M-codes are user M-code programs in `machine_config/m_codes/` (`M104`, `M106`, …).
Check they exist and are executable (`ls -l machine_config/m_codes/M1*`), that the INI's
`[RS274NGC] USER_M_PATH` points there, and restart LinuxCNC — `USER_M_PATH` is only read at
start. In the console, `S` works (`M106 S128`); it is converted to `P`.

Each of these programs is a short stub; the request to the machine backend (with LinuxCNC's
machine token, timeouts and the backend's error text) is in `machine_config/m_codes/ui_backend.py`
beside them, which must be there too. A program of your own can use it the same way:

```python
#!/usr/bin/env python3
import os, sys
_here = os.path.dirname(os.path.realpath(__file__))
sys.path[:0] = [_here, os.path.dirname(_here)]     # ui_backend.py is here or one folder up
import ui_backend

api = ui_backend.Backend()
try:
    api.post("/api/v1/ams/change", {"slot": int(float(sys.argv[1]))}, timeout=900)
except ui_backend.BackendError as exc:
    sys.exit(f"M199: {exc}")
```

## "extrude below minimum temp"

The cold-extrusion guard stopped an extruder move: heat the hotend above `min_extrude_temp`
first ({doc}`../getting-started/config-reference`).

## "the nozzle is too cold for a filament change"

An AMS change retracts and purges, so it is refused below `min_extrude_temp`. Heat the nozzle, then load
again. Nothing has moved.

## "Probe move would exceed Z's negative limit"

The probe did not trigger before Z's lower limit (`[stepper_z] position_min`). Check the probe
(pin, `!`), start higher, or lower `position_min` if the bed really is lower.

## LinuxCNC stops at a `loadrt`

*cannot open shared object file* — a Remora component is missing:
{doc}`../architecture/remora-components`.

## "LinuxCNC does not take commands (milltask does not answer)"

LinuxCNC's task controller hangs. The realtime part goes on, so a running program or macro can
keep moving; the on-screen E-stop still switches motion off.

1. Cut the motor power.
2. Do not restart LinuxCNC yet: the reason is lost with it. In a terminal, save what it hangs in:

   ```bash
   sudo gdb -p $(pgrep -x milltask) -batch -ex "thread apply all bt" > ~/milltask.txt
   ```

3. Restart LinuxCNC and report the file.

## "This machine's HAL has no jog guard"

In the machine service's log: the machine was generated before the guard existed. Generate it
again and restart LinuxCNC. See {doc}`../using/jogging`.

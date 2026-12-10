# Remora HAL components

The generated HAL files load LinuxCNC components from the
[Remora-m8p](https://github.com/q4yz/Remora-m8p) fork (`LinuxCNC/Components`), compiled with
`halcompile` into LinuxCNC's module directory:

```bash
sudo bash scripts/install_hal_components.sh              # all
sudo bash scripts/install_hal_components.sh extruder     # only these
```

The script builds the newest commit of the fork's `main` (`REMORA_REF=<branch|tag>` for
another). Each run also installs a root-owned copy as
`/usr/local/sbin/linuxcnc-ui-hal-components`; the sudoers rule from `install.sh` lets the
normal user run that copy (no arguments) without a password, so `scripts/update.sh` rebuilds
the components itself when the fork has new commits. The rule names the copy, not the script
in the project tree, which the user can edit. When the script changes in the repo,
`update.sh` asks for one manual `sudo` run, which refreshes the copy.

| Component | Used for |
|-----------|----------|
| `remora-spi`, `remora-eth-3.0` | the link to the Remora board |
| `PIDcontroller` | heater PID loops |
| `extruder` | the cold-extrusion guard (`min_extrude_temp`), flow, pressure advance |
| `jointshape` | input shaping, skew correction, the resonance test signal (X / Y) |
| `bedmesh` | bed mesh Z compensation, realtime in the Z joints |
| `rpi-monitor` | the host's CPU temperature and load |
| `remora-upload` | puts `config_<mcu>.txt` / `firmware.bin` on the board |

LinuxCNC stopping with *dlopen: …/<name>.so: cannot open shared object file* means that
component is not installed: run the script with its name.

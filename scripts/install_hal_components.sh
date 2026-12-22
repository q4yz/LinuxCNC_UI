#!/bin/bash
# Compile and install the LinuxCNC HAL components (and the remora-upload
# tool) from the Remora fork
# (https://github.com/q4yz/Remora-m8p, LinuxCNC/Components) into
# LinuxCNC's module directory, so `loadrt remora-spi` etc. in the
# generated machine.hal find their .so. Run as root — the module
# directory belongs to root:
#
#   sudo bash scripts/install_hal_components.sh              # all components
#   sudo bash scripts/install_hal_components.sh remora-spi   # only these
#
# The newest commit of the fork's main branch is built (it only gets bug
# fixes). Override with REMORA_REPO=<git url> / REMORA_REF=<branch|tag>.
# The source is cloned to a temp dir — nothing is written to this repo.
#
# install.sh runs this once. Each run also installs a root-owned copy of
# this script as /usr/local/sbin/linuxcnc-ui-hal-components, which the
# sudoers rule from install.sh lets the normal user run without a
# password (no arguments). scripts/update.sh runs that copy when the fork
# has new commits, so updates rebuild the HAL components by themselves.
# The rule names the root-owned copy, never this file: the project tree
# belongs to the user, and a rule on a file the user can edit would be
# root for anything. When this script changes in the repo, update.sh says
# to run it once by hand, which refreshes the copy.
#
# Without it LinuxCNC stops at the first loadrt:
#   remora-spi: dlopen: /usr/lib/linuxcnc/modules/remora-spi.so: cannot open shared object file
set -e

if [ "$EUID" -ne 0 ]; then
    echo "Error: run as root (sudo bash $0)" >&2
    exit 1
fi

# The copy the passwordless sudoers rule runs (install.sh section 10).
SUDO_COPY="/usr/local/sbin/linuxcnc-ui-hal-components"
SELF="$(realpath "${BASH_SOURCE[0]}")"
if [ "$SELF" != "$SUDO_COPY" ]; then
    install -o root -g root -m 0755 "$SELF" "$SUDO_COPY"
fi

REMORA_REPO="${REMORA_REPO:-https://github.com/q4yz/Remora-m8p.git}"
REMORA_REF="${REMORA_REF:-main}"
# Which fork commit is installed — scripts/update.sh compares it with the
# fork's current main to tell the operator a re-run is due.
STATE_FILE="/var/lib/linuxcnc-ui/hal-components.commit"
# Userspace Python components (loadusr) go on PATH under these names.
USER_BIN_DIR="/usr/local/bin"

# module name -> source below LinuxCNC/Components. The module name is
# what machine.hal loadrt's (= the source's file name). Each source's
# own folder is on halcompile's include path, so remora-spi.c's
# `#include "bcm2835.c"` etc. resolve.
declare -A SOURCES=(
    [remora-spi]="Remora-spi/remora-spi.c"
    [remora-eth-3.0]="Remora-eth/remora-eth-3.0.c"
    [remora_lpc]="Remora/remora_lpc.c"
    [PIDcontroller]="PIDcontroller/PIDcontroller.c"
    # The extruder's cold-extrusion guard (min_extrude_temp), generated
    # HAL loads it for every extruder with a sensor and a joint:
    #   loadrt extruder names=extruder-<id>
    [extruder]="Extruder/extruder.comp"
    # Every heater's safety: E-stop / link gate, min / max temperature and
    # thermal runaway, faults chained into the E-stop latch:
    #   loadrt heater names=heater-<id>,...
    [heater]="Heater/heater.comp"
    # Input shaping / skew / resonance test on X and Y (Cartesian Remora,
    # [input_shaper] / [skew_correction] / [adxl345]):
    #   loadrt jointshape names=shape-j0,shape-j1
    [jointshape]="JointShape/jointshape.comp"
    [nvmpg]="NVMPG/nvmpg.c"
    [PRUencoder]="PRUencoder/PRUencoder.c"
    [rpi-monitor]="RPiMonitor/rpi_monitor.py"
    # Bed mesh Z compensation in realtime, in the Z joints; generated HAL
    # loads it for a machine with [bed_mesh]:
    #   loadrt bedmesh names=bed-mesh
    [bedmesh]="BedMesh/bedmesh.comp"
    # AMS feed-assist in realtime (high-water feed-forward, buffer trim,
    # ratio adaptation, jam pause):
    #   loadrt ams_feed names=ams-feed
    [ams_feed]="AmsFeed/ams_feed.comp"
    # Generic USB serial IO board userspace HAL component (REMORA_SERIAL_NODE):
    #   loadusr -Wn io-<name> io-board --name=<name> --serial=...
    [io-board]="IoBoard/io-board.c"
    # Not a HAL module: the tool that puts config.txt on a Remora SPI
    # board's SD card. Generated machine.hal files run it at every
    # LinuxCNC start, before `loadrt remora-spi`:
    #   loadusr -w remora-upload --sync [--spi-cs-pin PC10 -s 1000000] config_mcu.txt
    [remora-upload]="../Tools/remora-upload/remora-upload.c"
)
ALL=(remora-spi remora-eth-3.0 remora_lpc PIDcontroller extruder heater jointshape bedmesh ams_feed io-board nvmpg PRUencoder rpi-monitor remora-upload)
# LinuxCNC runs as the normal user, so `loadusr remora-upload` does too:
# it needs the spidev node and — for a GPIO chip select (BTT CB1) — the
# gpiochip nodes. Raspberry Pi OS already has both groups; reuse them.
REAL_USER="${SUDO_USER:-}"
SPI_GROUP="spi"
GPIO_GROUP="gpio"
UDEV_RULE="/etc/udev/rules.d/99-linuxcnc-ui-spidev.rules"

if [ $# -gt 0 ]; then
    SELECTED=("$@")
else
    SELECTED=("${ALL[@]}")
fi
for name in "${SELECTED[@]}"; do
    if [ -z "${SOURCES[$name]}" ]; then
        echo "Error: unknown component '$name' (known: ${ALL[*]})" >&2
        exit 2
    fi
done

# halcompile ships in linuxcnc-uspace-dev; the Remora drivers' bcm2835
# code needs libcap's <sys/capability.h>.
if ! command -v halcompile >/dev/null 2>&1 || ! command -v git >/dev/null 2>&1 \
        || ! dpkg -s libcap-dev >/dev/null 2>&1; then
    echo "---> Installing build dependencies (linuxcnc-uspace-dev, libcap-dev, build-essential, git)..."
    apt-get update
    apt-get install -y linuxcnc-uspace-dev libcap-dev build-essential git
fi

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
echo "---> Fetching $REMORA_REPO ($REMORA_REF)..."
git clone --quiet --depth 1 --branch "$REMORA_REF" "$REMORA_REPO" "$WORK_DIR/remora"
COMMIT="$(git -C "$WORK_DIR/remora" rev-parse HEAD)"
COMPONENTS_DIR="$WORK_DIR/remora/LinuxCNC/Components"
echo "Building from commit ${COMMIT:0:12}"

INSTALLED=()
FAILED=()
cd "$COMPONENTS_DIR"
for name in "${SELECTED[@]}"; do
    src="${SOURCES[$name]}"
    echo -e "\n---> $name ($src)"
    if [[ "$src" == *.py ]]; then
        # Userspace component: loadusr -Wn rpi-monitor rpi-monitor
        if install -m 0755 "$src" "$USER_BIN_DIR/$name"; then
            INSTALLED+=("$name")
        else
            FAILED+=("$name")
        fi
    elif [ "$name" = "remora-upload" ]; then
        if gcc -O2 -Wall -o "$WORK_DIR/remora-upload" "$src" \
                && install -m 0755 "$WORK_DIR/remora-upload" "$USER_BIN_DIR/remora-upload"; then
            INSTALLED+=("$name")
            # spidev / gpiochip nodes are root-only by default (Armbian on the CB1).
            groupadd -f "$SPI_GROUP"
            groupadd -f "$GPIO_GROUP"
            cat > "$UDEV_RULE" <<EOF
SUBSYSTEM=="spidev", GROUP="$SPI_GROUP", MODE="0660"
SUBSYSTEM=="gpio", KERNEL=="gpiochip*", GROUP="$GPIO_GROUP", MODE="0660"
EOF
            udevadm control --reload-rules 2>/dev/null || true
            udevadm trigger --subsystem-match=spidev --subsystem-match=gpio 2>/dev/null || true
            if [ -n "$REAL_USER" ] && [ "$REAL_USER" != "root" ]; then
                usermod -aG "$SPI_GROUP,$GPIO_GROUP" "$REAL_USER"
                echo "$REAL_USER is in groups $SPI_GROUP, $GPIO_GROUP (takes effect after: sudo systemctl restart linuxcnc-ui-system)"
            fi
            ls /dev/spidev* >/dev/null 2>&1 \
                || echo "NOTE: no /dev/spidev* — enable SPI (dtparam=spi=on on a Pi, the spidev overlay on a CB1) and reboot"
        else
            FAILED+=("$name")
        fi
    elif [ "$name" = "io-board" ]; then
        if gcc -std=gnu99 -DULAPI -O2 -Wall -I/usr/include/linuxcnc \
                -I../../Firmware/FirmwareSource/Remora-OS6/drivers/can \
                -o "$WORK_DIR/io-board" IoBoard/io-board.c IoBoard/io_board_core.c IoBoard/io_board_sim.c \
                -llinuxcnchal -lm \
                && install -m 0755 "$WORK_DIR/io-board" "$USER_BIN_DIR/io-board"; then
            INSTALLED+=("$name")
        else
            FAILED+=("$name")
        fi
    elif halcompile --install "$src"; then
        INSTALLED+=("$name")
    else
        FAILED+=("$name")
    fi
done

# Only a complete run counts as "this commit is installed".
if [ ${#FAILED[@]} -eq 0 ] && [ $# -eq 0 ]; then
    mkdir -p "$(dirname "$STATE_FILE")"
    echo "$COMMIT" > "$STATE_FILE"
fi

MOTMOD=$(find /usr/lib/linuxcnc /usr/lib/*/linuxcnc -name 'motmod.so' 2>/dev/null | head -n 1 || true)
echo -e "\n=========================================="
echo " Remora-m8p commit:        ${COMMIT:0:12} ($REMORA_REF)"
echo " HAL components installed: ${INSTALLED[*]:-none}"
[ -n "$MOTMOD" ] && echo " Module directory:         $(dirname "$MOTMOD")"
if [ ${#FAILED[@]} -gt 0 ]; then
    echo " FAILED:                   ${FAILED[*]} (see the compiler output above)"
    echo "=========================================="
    exit 1
fi
echo "=========================================="

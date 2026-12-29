#!/bin/bash
# The operator's own M-codes belong in machine_config/m_codes/user, where
# LinuxCNC looks first and updates change nothing. This moves there what was
# edited or added beside the defaults, puts the defaults back, and adds the
# folder to the machine.ini files from before it existed.
#
# Run by update.sh (before git moves) and activate_ui.sh; nothing to do is
# the normal case. A file that is in user/ already is kept: the edited default
# goes beside it as <name>.old.
set -e
cd "$(dirname "$0")/.."

CODES="machine_config/m_codes"

for file in "$CODES"/M1[0-9][0-9] "$CODES"/*.ngc; do
    [ -f "$file" ] || continue
    if git ls-files --error-unmatch "$file" >/dev/null 2>&1; then
        TRACKED=1
        if git -c core.fileMode=false diff --quiet HEAD -- "$file"; then continue; fi
    else
        TRACKED=0
    fi
    name="$(basename "$file")"
    mkdir -p "$CODES/user"
    target="$CODES/user/$name"
    if [ -e "$target" ]; then target="$target.old"; fi
    cp -p --backup=numbered "$file" "$target"
    # ui_backend.py is one folder up from here
    sed -i 's#^sys\.path\.insert(0, os\.path\.dirname(os\.path\.realpath(__file__)))$#_here = os.path.dirname(os.path.realpath(__file__))\nsys.path[:0] = [_here, os.path.dirname(_here)]#' "$target"
    if [ "$TRACKED" -eq 1 ]; then git checkout -q HEAD -- "$file"; else rm "$file"; fi
    echo "Your $name is in $target now"
done

for ini in machine_config/machines/*/config/machine.ini machine_config/machines/*/configs/machine.ini; do
    [ -f "$ini" ] || continue
    if grep -qE '^(USER_M_PATH|SUBROUTINE_PATH) *=.*/m_codes/user' "$ini"; then continue; fi
    sed -i -E 's#^((USER_M_PATH|SUBROUTINE_PATH) *= *)((.*:)?([^:]*/machine_config/m_codes)(:.*)?)$#\1\5/user:\3#' "$ini"
done

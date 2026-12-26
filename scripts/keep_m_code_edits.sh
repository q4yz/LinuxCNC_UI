# Sourced by update.sh: the operator's own edits in the M-code files
# (machine_config/m_codes, e.g. a line in ams_unload.ngc) survive an update.
#
# git leaves an edited file alone while the update does not change it. If it
# does, git would refuse the whole update; here the edit is merged into the new
# version instead. Both changed the same lines: the update stops before it
# changes anything and names the file.
#
#   set_aside_m_code_edits <target commit> <work dir>   before git moves
#   apply_m_code_edits                                  after it
#   restore_m_code_edits                                in the exit trap

M_CODE_MINE=""      # the operator's files, until they are back in place
M_CODE_MERGED=""

set_aside_m_code_edits() {
    local target="$1" file name conflicts=""
    local mine="$2/m_codes.mine" merged="$2/m_codes.merged"
    rm -rf "$mine" "$merged"
    mkdir -p "$mine" "$merged"
    while IFS= read -r file; do
        # not touched by the update, or deleted by hand: git's own business
        if [ ! -f "$file" ] || git diff --quiet HEAD "$target" -- "$file"; then continue; fi
        name="$(basename "$file")"
        cp -p "$file" "$mine/$name"
        git show "HEAD:$file" > "$2/base"
        if ! git show "$target:$file" > "$2/theirs" 2>/dev/null \
            || ! git merge-file -p "$file" "$2/base" "$2/theirs" > "$merged/$name"; then
            conflicts="$conflicts $name"
        fi
    done < <(git diff --name-only HEAD -- machine_config/m_codes)

    if [ -n "$conflicts" ]; then
        FAIL_MESSAGE="Nothing was updated: your changes in$conflicts (machine_config/m_codes) and the update change the same lines. Note your changes, put the original back with 'git checkout HEAD -- machine_config/m_codes/<file>', update, and make them again."
        echo "Error: $FAIL_MESSAGE" >&2
        return 1
    fi
    M_CODE_MINE="$mine"
    M_CODE_MERGED="$merged"
    for file in "$mine"/*; do
        [ -e "$file" ] || continue
        git checkout HEAD -- "machine_config/m_codes/$(basename "$file")"
    done
}

# cat: the file keeps its mode
apply_m_code_edits() {
    local file
    for file in "$M_CODE_MERGED"/*; do
        [ -e "$file" ] || continue
        cat "$file" > "machine_config/m_codes/$(basename "$file")"
        echo "Kept your changes in $(basename "$file")"
    done
    M_CODE_MINE=""
    M_CODE_MERGED=""
}

restore_m_code_edits() {
    local file
    [ -n "$M_CODE_MINE" ] || return 0
    for file in "$M_CODE_MINE"/*; do
        [ -e "$file" ] || continue
        cat "$file" > "machine_config/m_codes/$(basename "$file")"
    done
    M_CODE_MINE=""
}

#!/bin/bash
# Build the C99 G-code converter shared library (backend/common/core/libgcode_fast.so).
#
# Usage:
#   bash scripts/build_gcode_fast.sh [--force]
#
# Exits 0 cleanly if no C compiler is installed — the backend falls back
# automatically to the pure-Python converter in that case.
set -e

PROJECT_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SRC="$PROJECT_DIR/backend/common/core/_gcode_fast.c"
OUT="$PROJECT_DIR/backend/common/core/libgcode_fast.so"
TMP="$OUT.tmp.$$"

if [ ! -f "$SRC" ]; then
    echo "build_gcode_fast: source not found ($SRC), skipping." >&2
    exit 0
fi

if [ "$1" != "--force" ] && [ -f "$OUT" ] && [ "$OUT" -nt "$SRC" ]; then
    echo "build_gcode_fast: $OUT is up to date."
    exit 0
fi

CC="${CC:-}"
if [ -z "$CC" ]; then
    if command -v gcc >/dev/null 2>&1; then
        CC=gcc
    elif command -v cc >/dev/null 2>&1; then
        CC=cc
    elif command -v clang >/dev/null 2>&1; then
        CC=clang
    else
        echo "build_gcode_fast: no C compiler found; G-code converter will use pure-Python fallback." >&2
        exit 0
    fi
fi

echo "Building G-code C accelerator ($OUT) with $CC..."
trap 'rm -f "$TMP"' EXIT
"$CC" -O3 -shared -fPIC -Wall -Wextra -o "$TMP" "$SRC" -lm
mv -f "$TMP" "$OUT"
trap - EXIT
echo "Built $OUT"

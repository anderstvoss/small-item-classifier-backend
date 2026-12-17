#!/usr/bin/env bash
# Run after PlatformIO compilation to create uniquely named MCU release assets.
set -euo pipefail
board="${1:?Usage: package-firmware.sh <pio-board-environment> [output-directory]}"
output="${2:-out}"
build="mcu/.pio/build/$board"
mkdir -p "$output"
if [ -f "$build/firmware.uf2" ]; then
  cp "$build/firmware.uf2" "$output/mcu-$board.uf2"
elif [ -f "$build/firmware.bin" ]; then
  cp "$build/firmware.bin" "$output/mcu-$board-firmware.bin"
else
  echo "PlatformIO did not produce UF2 or BIN firmware for $board" >&2
  exit 1
fi
(cd "$output" && sha256sum mcu-* > SHA256SUMS)
echo "Packaged $board under $output"

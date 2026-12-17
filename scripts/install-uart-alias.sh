#!/usr/bin/env bash
# Explicit host migration, not part of application-only release activation.
set -euo pipefail
die() { echo "UART alias: $*" >&2; exit 1; }
[[ $EUID == 0 ]] || die "Run with sudo on the Pi"
[[ $# == 0 ]] || die "No arguments expected"
grep -aq 'Raspberry Pi 4 Model' /proc/device-tree/model || die "Pi 4 only"
[[ -c /dev/ttyAMA0 ]] || die "ttyAMA0 missing; enable UART and disable Bluetooth first"
dt=$(tr -d '\000' < /proc/device-tree/aliases/serial0)
[[ -n "$dt" ]] || die "No primary device-tree serial alias"
[[ "$(readlink -f /sys/class/tty/ttyAMA0/device/of_node)" == "/sys/firmware/devicetree/base$dt" ]] ||
  die "ttyAMA0 is not the primary UART; refusing to remap"
if [[ -e /dev/serial0 || -L /dev/serial0 ]]; then
  [[ "$(readlink -f /dev/serial0)" == /dev/ttyAMA0 ]] || die "Existing serial0 resolves elsewhere"
fi
root=$(cd "$(dirname "$0")/.." && pwd)
src="$root/image/rootfs-overlay/etc/udev/rules.d/99-classifier-uart.rules"
dst=/etc/udev/rules.d/99-classifier-uart.rules
if [[ -e "$dst" || -L "$dst" ]]; then
  [[ -f "$dst" && ! -L "$dst" ]] && cmp -s "$src" "$dst" ||
    die "Existing local rule differs; review manually"
else
  install -D -m 0644 "$src" "$dst"
fi
udevadm control --reload-rules
udevadm trigger --subsystem-match=tty --sysname-match=ttyAMA0
udevadm settle
[[ "$(readlink -f /dev/serial0)" == /dev/ttyAMA0 && -c /dev/serial0 ]] ||
  die "Alias failed to resolve; inspect udev rules"
echo "UART alias is ready: /dev/serial0 -> ttyAMA0"

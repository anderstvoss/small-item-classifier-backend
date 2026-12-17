#!/usr/bin/env bash
# Supervised OS migration for existing Pi4 appliances; application updater is separate.
set -euo pipefail
if (( EUID != 0 )); then echo "Run as root" >&2; exit 1; fi
[[ "${1:-}" == --ack-idle ]] || { echo "Disconnect/idle machinery, close GUI, then pass --ack-idle [--skip-apt]" >&2; exit 2; }
shift
skip=0
if [[ "${1:-}" == --skip-apt ]]; then skip=1; shift; fi
(( $# == 0 )) || exit 2
[[ "$(tr -d '\000' </proc/device-tree/model)" == "Raspberry Pi 4 Model B"* ]] || { echo "Pi 4 only" >&2; exit 1; }
repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
overlay="$repo/image/rootfs-overlay"
boot=/boot/firmware/config.txt
test -f "$boot"
systemctl stop small-item-classifier.service
if (( ! skip )); then
  apt-get update
  apt-get install -y --no-install-recommends iproute2 v4l-utils gpiod raspi-utils-core
fi
getent group spi >/dev/null || groupadd --system spi
usermod -aG spi classifier
install -D -m 0755 "$overlay/usr/local/libexec/sic-serial-alias" /usr/local/libexec/sic-serial-alias
install -D -m 0644 "$overlay/etc/udev/rules.d/99-sic-hardware.rules" /etc/udev/rules.d/99-sic-hardware.rules
# Install launchers independently of the application release; never clobber user files.
install -D -m 0755 "$overlay/usr/local/libexec/sic-install-gui-launchers" /usr/local/libexec/sic-install-gui-launchers
/usr/local/libexec/sic-install-gui-launchers /etc/skel
if getent passwd pi >/dev/null; then
  runuser -u pi -- /usr/local/libexec/sic-install-gui-launchers
fi
# Retire only the exact temporary rules observed during commissioning.
# Verify the primary UART mapping before taking away its fallback.
backup=""
retire_rule() {
  local file="$1" expected="$2"
  if [[ -f "$file" && ! -L "$file" ]] && [[ "$(cat "$file")" == "$expected" ]]; then
    if [[ -z "$backup" ]]; then
      backup="$(mktemp -d /var/backups/sic-udev.XXXXXXXX)"
      chmod 0700 "$backup"
    fi
    mv -- "$file" "$backup/"
    echo "Archived superseded $file in $backup"
  elif [[ -e "$file" || -L "$file" ]]; then
    echo "Preserving unrecognized rule $file; review for conflicts" >&2
  fi
}
if /usr/local/libexec/sic-serial-alias ttyAMA0 >/dev/null; then
  retire_rule /etc/udev/rules.d/99-classifier-uart.rules 'SUBSYSTEM=="tty", KERNEL=="ttyAMA0", SYMLINK+="serial0"'
fi
retire_rule /etc/udev/rules.d/99-sic-spi.rules 'SUBSYSTEM=="spidev", GROUP="spi", MODE="0660"'
reload_hardware() {
  udevadm control --reload-rules &&
  udevadm trigger --action=add --subsystem-match=spidev &&
  udevadm trigger --action=add --subsystem-match=tty --sysname-match="ttyAMA*" &&
  udevadm trigger --action=add --subsystem-match=tty --sysname-match="ttyS*" &&
  udevadm settle --timeout=30
}
verify_hardware() {
  [[ -c /dev/serial0 && -c /dev/spidev0.0 ]] &&
  /usr/local/libexec/sic-serial-alias "$(basename "$(readlink -f /dev/serial0)")" >/dev/null &&
  runuser -u classifier -- test -r /dev/serial0 &&
  runuser -u classifier -- test -w /dev/serial0 &&
  runuser -u classifier -- test -r /dev/spidev0.0 &&
  runuser -u classifier -- test -w /dev/spidev0.0
}
if ! reload_hardware || ! verify_hardware; then
  if [[ -n "$backup" ]]; then
    cp -p -- "$backup/"*.rules /etc/udev/rules.d/
    reload_hardware || true
    echo "Restored archived temporary rules after verification failure." >&2
  fi
  echo "Hardware rule verification failed; inspect the device tree and permissions before activation." >&2
  exit 1
fi
if [[ "$(tail -n 2 "$boot")" != $'core_freq=500\ncore_freq_min=500' ]]; then
  cp -p "$boot" "$boot.sic-before-$(date +%Y%m%d-%H%M%S)"
  printf '\n[all]\n# SIC: fixed core clock for WS2812B\ncore_freq=500\ncore_freq_min=500\n' >> "$boot"
fi
echo "Primary UART: $(readlink -f /dev/serial0)"
ls -l /dev/spidev0.0
echo "OS migration complete. Reboot to apply firmware settings; classifier remains stopped until restarted/rebooted."

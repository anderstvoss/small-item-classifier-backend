#!/usr/bin/env bash
# Install a trusted, committed Git revision onto an existing Raspberry Pi OS.
# Never run the image/chroot hooks against the live root filesystem.
set -euo pipefail
umask 022
repo="$(cd "$(dirname "$0")/.." && pwd)"
appliance=0
rdp_user=
plan=0
usage() {
  cat <<'EOF'
Usage: sudo bash scripts/install-pi.sh [--rdp-user USER] [--appliance]
       bash scripts/install-pi.sh --plan [--rdp-user USER] [--appliance]

Default: install classifier, CSI/USB camera GUI and diagnostics, no hardware
service or network configuration changes.
--rdp-user USER  Install xrdp/Xorg/Openbox for an existing local password user.
--appliance      Install hardware/boot and updater units, but never start or
                 enable them; review UART/SPI/GPIO wiring before activation.
--plan           Print intended changes without root or modifying the system.
EOF
}
die() { echo "Error: $*" >&2; exit 1; }
while (( $# )); do
  case "$1" in
    --appliance) appliance=1; shift ;;
    --rdp-user) (( $# >= 2 )) && [[ "$2" =~ ^[a-z_][a-z0-9_-]*$ ]] || die "Provide an existing local username"; rdp_user="$2"; shift 2 ;;
    --plan) plan=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown option: $1" ;;
  esac
done
echo "Install committed classifier release and Debian ARM64 Python dependencies."
if [[ -n "$rdp_user" ]]; then
  echo "RDP: xrdp TCP 3389, separate Xorg session, existing account: $rdp_user"
fi
if (( appliance )); then
  echo "Appliance: install inactive systemd units, config and updater; no GPIO/UART/SPI activation."
fi
echo "Preserve existing network, SSH, hostname, passwords, firmware and boot target."
(( ! plan )) || exit 0
(( EUID == 0 )) || die "Run with sudo on the Raspberry Pi, not on WSL"
[[ "$(dpkg --print-architecture)" == arm64 ]] || die "ARM64 Raspberry Pi OS required"
[[ -r /proc/device-tree/model ]] && grep -aq 'Raspberry Pi 4 Model' /proc/device-tree/model || die "This installer targets Raspberry Pi 4"
. /etc/os-release
[[ "$VERSION_CODENAME" == trixie ]] || die "Debian/Raspberry Pi OS Trixie required"
# Explicitly trust this checkout only: the operator selected it with sudo.
git_repo=(git -c "safe.directory=$repo" -C "$repo")
sha="$("${git_repo[@]}" rev-parse --verify HEAD)"
[[ "$sha" =~ ^[0-9a-f]{40}$ ]] || die "Cannot identify source revision"
base=/opt/small-item-classifier
release="$base/releases/$sha"
current="$base/current"
config=/etc/small-item-classifier/config.yaml
exec 9>/run/lock/sic-native-install.lock
flock -n 9 || die "Another native install is running"
if [[ -e "$current" || -L "$current" ]]; then
  [[ -L "$current" && "$(readlink -f "$current")" == "$release" ]] ||
    die "A different release is installed. Use classifier-update (appliance) or remove/migrate explicitly; no automatic switch."
  [[ -x "$release/.venv/bin/small-item-classifier" ]] || die "Active release is incomplete"
elif [[ -e "$release" || -L "$release" ]]; then
  die "Existing inactive release at $release; inspect before retrying"
fi
if (( appliance )); then
  for unit in small-item-classifier.service small-item-boot-ok.service small-item-updater-recover.service; do
    if systemctl is-active --quiet "$unit"; then
      die "$unit is active; stop only after confirming the MCU is idle"
    fi
  done
fi
if [[ -n "$rdp_user" ]]; then
  entry="$(getent passwd "$rdp_user")" || die "User does not exist: $rdp_user"
  IFS=: read -r _ _ uid _ _ rdp_home shell <<< "$entry"
  [[ "$uid" -ge 1000 && "$uid" -lt 65534 && "$shell" != */nologin && "$shell" != */false && -d "$rdp_home" ]] ||
    die "Choose an existing non-system login account"
  [[ "$(passwd -S "$rdp_user" | awk '{print $2}')" == P ]] ||
    die "RDP requires an existing password; set one separately with passwd"
fi
apt-get -o APT::Update::Error-Mode=any update
apt-get install -y --no-install-recommends \
  git ca-certificates python3-venv python3-pip python3-setuptools python3-wheel \
  python3-numpy python3-opencv python3-serial python3-yaml python3-libgpiod \
  python3-picamera2 python3-spidev python3-tk python3-pil python3-pil.imagetk v4l-utils
install -d -m 0755 "$base" "$base/releases" /etc/small-item-classifier
created=0
cleanup() {
  if (( created )) && [[ ! -L "$current" ]]; then rm -rf -- "$release"; fi
}
trap cleanup EXIT
if [[ ! -L "$current" ]]; then
  mkdir "$release"
  created=1
  # Git archive excludes secrets/untracked config and local edits by design.
  "${git_repo[@]}" archive HEAD | tar -x -C "$release"
  python3 -m venv --system-site-packages "$release/.venv"
  "$release/.venv/bin/python" -m pip install --no-deps --no-build-isolation "$release"
fi
py="$release/.venv/bin/python"
# Use the shipped reference configuration for deterministic smoke testing,
# independent of the operator's own calibration. No hardware is opened.
runuser -u nobody -- "$py" - "$release/configs/sprinkles.yaml" <<'PY'
import sys
import cv2, numpy, serial, yaml, gpiod, spidev, tkinter
from PIL import Image, ImageTk
from picamera2 import Picamera2
from small_item_classifier.config import load_config
from small_item_classifier.runtime import make_classifier, synthetic_self_test
cfg = load_config(sys.argv[1])
result = synthetic_self_test(make_classifier(cfg["classifier"], search_roi=cfg.get("roi")), cfg)
assert result["ok"], result
print("Unprivileged imports and synthetic classifier test: OK")
PY
# Never replace local configuration, even on a repeated installation.
if [[ ! -e "$config" && ! -L "$config" ]]; then
  install -m 0644 "$release/configs/sprinkles.yaml" "$config"
fi
[[ -f "$config" ]] || die "Invalid classifier config: $config"
"$py" -c 'import sys; from small_item_classifier.config import load_config; load_config(sys.argv[1])' "$config"
if (( created )); then
  "$py" - "$release" "$sha" <<'PY'
import hashlib, json, sys
from pathlib import Path
release = Path(sys.argv[1])
(release / ".prepared.json").write_text(json.dumps({
    "commit": sys.argv[2],
    "pyproject_sha256": hashlib.sha256((release / "pyproject.toml").read_bytes()).hexdigest(),
}) + "\n")
PY
  ln -s "releases/$sha" "$current"
  created=0
fi

# Do not silently replace any pre-existing system-managed file or unit.
install_once() {
  local src="$1" dst="$2" mode="$3"
  if [[ -e "$dst" || -L "$dst" ]]; then
    [[ -f "$dst" && ! -L "$dst" ]] || die "Unexpected file: $dst"
    if ! cmp -s "$src" "$dst"; then echo "Preserving existing $dst; review against $src" >&2; fi
  else
    install -D -m "$mode" "$src" "$dst"
  fi
}
if (( appliance )); then
  if ! id classifier >/dev/null 2>&1; then
    useradd --system --user-group --create-home --shell /usr/sbin/nologin classifier
  fi
  [[ "$(id -u classifier)" -gt 0 && "$(id -u classifier)" -lt 1000 &&
     "$(id -gn classifier)" == classifier ]] || die "Unexpected existing classifier account"
  usermod -a -G video,dialout,spi classifier
  install -d -m 0755 /var/lib/small-item-classifier
  install -d -m 0750 -o classifier -g classifier /var/lib/small-item-classifier/profiles
  overlay="$release/image/rootfs-overlay"
  # Do not change live UART or install a rule for a different primary UART.
  # Native boot configuration may still need the documented reboot first.
  if [[ -c /dev/ttyAMA0 && -r /proc/device-tree/aliases/serial0 ]] &&
     [[ "$(readlink -f /sys/class/tty/ttyAMA0/device/of_node)" == "/sys/firmware/devicetree/base$(tr -d '\000' < /proc/device-tree/aliases/serial0)" ]]; then
    install_once "$overlay/etc/udev/rules.d/99-classifier-uart.rules" /etc/udev/rules.d/99-classifier-uart.rules 0644
  else
    echo "UART not yet configured; run scripts/install-uart-alias.sh after boot configuration/reboot."
  fi
  install_once "$overlay/etc/default/small-item-boot-ok" /etc/default/small-item-boot-ok 0644
  install_once "$overlay/etc/small-item-classifier/updater.json" /etc/small-item-classifier/updater.json 0644
  install_once "$release/scripts/classifier_update.py" /usr/local/sbin/classifier-update 0755
  for unit in "$overlay"/etc/systemd/system/small-item-*; do
    install_once "$unit" "/etc/systemd/system/$(basename "$unit")" 0644
  done
  install -d -m 0755 /etc/systemd/system/small-item-classifier.service.d
  preview=/etc/systemd/system/small-item-classifier.service.d/90-native-preview.conf
  if [[ ! -e "$preview" && ! -L "$preview" ]]; then
    printf '[Service]\nEnvironment=SIC_PREVIEW_FILE=/run/small-item-classifier/remote-preview.jpg\n' > "$preview"
  fi
  systemctl daemon-reload
  runuser -u classifier -- test -w /var/lib/small-item-classifier/profiles
  echo "Appliance units installed; not enabled or started. Follow docs/native-pi-install.md."
fi
if [[ -n "$rdp_user" ]]; then
  apt-get install -y --no-install-recommends xrdp xorgxrdp xserver-xorg-core \
    openbox xterm dbus-x11
  # Default xrdp uses Debian's Xsession, which honors a user's .xsession.
  # Do not change the system-wide startwm script or replace an existing session.
  if [[ ! -e "$rdp_home/.xsession" && ! -L "$rdp_home/.xsession" ]]; then
    runuser -u "$rdp_user" -- sh -c 'umask 077; set -C; printf "%s\n" "#!/bin/sh" "exec openbox-session" > "$1"' sh "$rdp_home/.xsession"
    runuser -u "$rdp_user" -- chmod 0700 "$rdp_home/.xsession"
  else
    echo "Preserving existing $rdp_home/.xsession"
  fi
  if getent group ssl-cert >/dev/null && ! id -nG xrdp | grep -qw ssl-cert; then
    usermod -a -G ssl-cert xrdp
    systemctl restart xrdp
  fi
  if [[ -f /etc/systemd/system/small-item-classifier.service ]] && getent group classifier >/dev/null; then
    usermod -a -G classifier "$rdp_user"
  fi
  systemctl enable --now xrdp
  echo "RDP: connect to the Pi's existing LAN IP (TCP 3389), select Xorg, use $rdp_user and its password."
  echo "Keep RDP on a trusted LAN; do not port-forward TCP 3389 to the Internet."
fi
echo "Installed commit $sha at $current"
echo "GUI: $current/.venv/bin/small-item-desktop --config $config --configured-camera"
echo "No camera, MCU, physical display or RDP login has been hardware-validated by this installer."

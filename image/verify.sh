#!/usr/bin/env bash
# Inspect the built ARM64 root filesystem without needing physical Pi hardware.
# Usage: bash image/verify.sh [work-directory] [--displaylink] [--headless] [--enable-remote-access]
set -Eeuo pipefail
# rpi-image-gen uses podman unshare on ordinary-user builds. A host sudo
# chroot sees shifted ownership and can leave host-root-owned update.lock.
if (( EUID != 0 )); then
  exec podman unshare bash "$0" "$@"
fi
trap 'echo "Verification failed at line $LINENO: $BASH_COMMAND" >&2' ERR
work=work
if (( $# )) && [[ "$1" != --* ]]; then work="$1"; shift; fi
displaylink=0
graphics=1
remote=0
while (( $# )); do
  case "$1" in
    --displaylink) displaylink=1 ;;
    --headless) graphics=0 ;;
    --enable-remote-access) remote=1 ;;
    *) echo "Unknown verification flag: $1" >&2; exit 2 ;;
  esac
  shift
done
mapfile -d '' roots < <(find "$work" -maxdepth 2 -type d -path '*/chroot-*/filesystem' -print0)
(( ${#roots[@]} == 1 )) || { echo "Expected exactly one built rootfs, found ${#roots[@]}" >&2; exit 1; }
root="${roots[0]}"
echo "Inspecting $root"
test -f "$root/opt/small-item-classifier/current/pyproject.toml"
test -L "$root/opt/small-item-classifier/current"
chroot "$root" test -x /opt/small-item-classifier/current/.venv/bin/python
test -f "$root/etc/small-item-classifier/config.yaml"
test -x "$root/usr/local/sbin/classifier-update"
test -f "$root/etc/small-item-classifier/updater.json"
test -f "$root/etc/systemd/system/small-item-updater-check.timer"
test -L "$root/etc/systemd/system/multi-user.target.wants/small-item-updater-recover.service"
test -L "$root/etc/systemd/system/multi-user.target.wants/small-item-classifier.service"
test -L "$root/etc/systemd/system/multi-user.target.wants/small-item-boot-ok.service"
test -f "$root/boot/firmware/config.txt"
test -f "$root/boot/firmware/cmdline.txt"
grep -q "^enable_uart=1" "$root/boot/firmware/config.txt"
grep -q "^dtparam=spi=on" "$root/boot/firmware/config.txt"
grep -Fxq "core_freq=500" "$root/boot/firmware/config.txt"
grep -Fxq "core_freq_min=500" "$root/boot/firmware/config.txt"
test -x "$root/usr/local/libexec/sic-serial-alias"
test -f "$root/etc/udev/rules.d/99-sic-hardware.rules"
for package in iproute2 v4l-utils gpiod raspi-utils-core; do
  chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' "$package" | grep -qx installed
done
chroot "$root" test -x /usr/bin/pinctrl
chroot "$root" test -x /usr/bin/vcgencmd
chroot "$root" /opt/small-item-classifier/current/.venv/bin/small-item-led-test --help >/dev/null
grep -q "^dtoverlay=disable-bt" "$root/boot/firmware/config.txt"
grep -q "^dtoverlay=gpio-shutdown" "$root/boot/firmware/config.txt"
if grep -Eq '(^| )console=(serial0|ttyAMA0|ttyS0)' "$root/boot/firmware/cmdline.txt"; then
  echo "Serial console still owns the MCU UART" >&2
  exit 1
fi
# Run target ARM64 code in the same UID/GID mapping used by the builder.
chroot "$root" /opt/small-item-classifier/current/.venv/bin/python -c '
import importlib.util
import numpy, cv2, serial, yaml, gpiod, spidev, small_item_classifier
import tkinter
from PIL import Image, ImageTk
assert importlib.util.find_spec("picamera2"), "Picamera2 absent"
assert hasattr(gpiod, "request_lines"), "libgpiod v2 line API unavailable"
print("Python, camera package, GPIO, UART and SPI LED modules: OK")
'
# Updater runs separately from the application and does not need its venv.
chroot "$root" /usr/local/sbin/classifier-update status
# Verify unprivileged SPI permissions for the real classifier service.
chroot "$root" id -nG classifier | grep -qw spi
chroot "$root" runuser -u classifier -- test -w /var/lib/small-item-classifier/profiles
# Offline smoke test exercises the bundled default config without the CSI camera.
chroot "$root" /opt/small-item-classifier/current/.venv/bin/python -c '
from small_item_classifier.config import load_config
from small_item_classifier.runtime import make_classifier
import numpy as np
cfg = load_config("/etc/small-item-classifier/config.yaml")
assert cfg["serial"]["protocol"] == "byte", "Pi image must default to byte UART"
frame = np.full((cfg["camera"]["height"], cfg["camera"]["width"], 3), 255, dtype=np.uint8)
h, w = frame.shape[:2]
frame[h//2-45:h//2+45, w//2-45:w//2+45] = (255, 0, 0)
c = make_classifier(cfg["classifier"], search_roi=cfg["roi"])
result = c.classify(frame)
assert result.class_id == 1 and result.label == "red", result
print("Synthetic image → expected color class: OK")
'
# Home launchers are available to the default Pi account and future users.
test -x "$root/usr/local/libexec/sic-install-gui-launchers"
for script in start-classifier-gui.sh start-classifier-lighting.sh start-classifier-monitor.sh; do
  test -x "$root/etc/skel/$script"
  if chroot "$root" getent passwd pi >/dev/null; then
    chroot "$root" runuser -u pi -- test -x "/home/pi/$script"
  fi
done
# Check shared Openbox setup independently of local/remote display servers.
for package in openbox tint2 pcmanfm; do
  chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' "$package" | grep -qx installed
done
grep -Fq "/.venv/bin/small-item-operator" "$root/etc/xdg/openbox/menu.xml"
grep -Fq "/.venv/bin/small-item-operator" "$root/etc/xdg/openbox/autostart"
chroot "$root" test -x "/opt/small-item-classifier/current/.venv/bin/small-item-operator"
grep -Fq "tint2 &" "$root/etc/xdg/openbox/autostart"
# Verify graphical boot policy independently of DisplayLink.
if (( graphics )); then
  [[ "$(chroot "$root" systemctl get-default)" == graphical.target ]]
  for package in lightdm lightdm-gtk-greeter; do
    chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' "$package" | grep -qx installed
  done
  test -L "$root/etc/systemd/system/graphical.target.wants/lightdm.service"
  test -L "$root/etc/systemd/system/lightdm.service.wants/sic-display-layout.timer"
  test -x "$root/usr/local/sbin/sic-display-layout"
  test -x "$root/usr/local/sbin/sic-display-setup"
  test -f "$root/etc/lightdm/lightdm.conf.d/90-sic-display.conf"
  test -f "$root/usr/share/xsessions/openbox.desktop"
  chroot "$root" /usr/bin/python3 /usr/local/sbin/sic-display-layout --help >/dev/null
  if (( displaylink )); then
    test -f "$root/etc/systemd/system/lightdm.service.d/90-sic-displaylink.conf"
  fi
  echo "Graphical greeter and automatic display management: configured (offline only)"
else
  [[ "$(chroot "$root" systemctl get-default)" == multi-user.target ]]
  test ! -e "$root/usr/local/sbin/sic-display-layout"
  test ! -L "$root/etc/systemd/system/graphical.target.wants/lightdm.service"
  if chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' lightdm 2>/dev/null | grep -qx installed; then
    echo "Unexpected LightDM in headless image; inspect stale rootfs/custom config" >&2
    exit 1
  fi
  echo "Headless boot: configured"
fi
# Compare the actual target filesystem with the build option; detect stale output.
if (( displaylink )); then
  test -f "$root/etc/small-item-classifier/displaylink-enabled"
  chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' displaylink-driver | grep -qx installed
  test -L "$root/etc/systemd/system/multi-user.target.wants/displaylink-driver.service"
  grep -Eq '^[[:space:]]*dtoverlay=vc4-kms-v3d([,[:space:]]|$)' "$root/boot/firmware/config.txt"
  if grep -Eq '^[[:space:]]*dtoverlay=vc4-fkms-v3d([,[:space:]]|$)' "$root/boot/firmware/config.txt"; then
    echo "DisplayLink requires full KMS, not FKMS" >&2
    exit 1
  fi
  shopt -s nullglob
  kernels=("$root"/lib/modules/*-rpi-v8)
  (( ${#kernels[@]} > 0 ))
  for dir in "${kernels[@]}"; do
    chroot "$root" modinfo -k "${dir##*/}" evdi >/dev/null
  done
  echo "DisplayLink package, target kernel EVDI modules and service: OK (offline only)"
else
  test ! -e "$root/etc/small-item-classifier/displaylink-enabled"
  if chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' displaylink-driver 2>/dev/null | grep -qx installed; then
    echo "Unexpected DisplayLink driver in default-off image; inspect stale rootfs/custom config" >&2
    exit 1
  fi
fi
if (( remote )); then
  test -f "$root/etc/small-item-classifier/remote-access-enabled"
  for unit in sic-remote-firewall.service sic-remote-ssh.service avahi-daemon.service systemd-networkd.service; do
    test "$(chroot "$root" systemctl is-enabled "$unit")" = enabled
  done
  test "$(chroot "$root" systemctl is-enabled ssh.service || true)" = masked
  test "$(chroot "$root" systemctl is-enabled ssh.socket || true)" = masked
  test ! -e "$root/opt/small-item-classifier/current/remote-access"
  if compgen -G "$root/etc/ssh/ssh_host_*_key" >/dev/null; then
    echo "Image contains reusable SSH host private keys" >&2; exit 1
  fi
  # Offline rootfs lacks devtmpfs after image generation. Use a private
  # mount namespace and always remove transient validation keys.
  unshare --mount --propagation private bash "$(dirname "${BASH_SOURCE[0]}")/verify-ssh.sh" "$root"
  if grep -Eq '^desktop=(both|vnc)$' "$root/etc/small-item-classifier/remote-access-enabled"; then
    test "$(chroot "$root" systemctl is-enabled sic-remote-desktop.service)" = enabled
    chroot "$root" test -x /usr/bin/Xtigervnc
    chroot "$root" test -x /usr/local/libexec/sic-remote-desktop
  fi
  if grep -Eq '^desktop=(both|rdp)$' "$root/etc/small-item-classifier/remote-access-enabled"; then
    for package in xrdp xorgxrdp; do
      chroot "$root" dpkg-query -W -f='${db:Status-Status}\n' "$package" | grep -qx installed
    done
    test "$(chroot "$root" systemctl is-enabled xrdp.service)" = enabled
    test -f "$root/etc/systemd/system/xrdp.service.d/90-sic-firewall.conf"
    test ! -e "$root/etc/ssl/private/ssl-cert-snakeoil.key"
    grep -qx 'AllowRootLogin=false' "$root/etc/xrdp/sesman.ini"
    grep -qx 'TerminalServerUsers=sic-rdp-login' "$root/etc/xrdp/sesman.ini"
    grep -qx 'AlwaysGroupCheck=true' "$root/etc/xrdp/sesman.ini"
    rdp_user="$(sed -n 's/^rdp_user=//p' "$root/etc/small-item-classifier/rdp-enabled")"
    chroot "$root" id -nG "$rdp_user" | grep -qw sic-rdp-login
    grep -Fxq 'exec openbox-session' "$root/home/$rdp_user/.xsession"
    grep -Fq '3389' "$root/etc/nftables.d/sic-remote.nft"
  else
    test ! -e "$root/etc/small-item-classifier/rdp-enabled"
  fi
  bash "$(dirname "${BASH_SOURCE[0]}")/verify-network.sh" "$root"
  echo "Remote access configuration verified offline (not booted or connected)"
else
  test ! -e "$root/etc/small-item-classifier/remote-access-enabled"
  test ! -e "$root/etc/systemd/system/sic-remote-ssh.service"
fi
echo "PASS: image software and boot configuration verified; camera/MCU hardware still untested"

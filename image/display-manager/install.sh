#!/bin/bash
# Run in the target rootfs. On an already running Pi, install only while idle.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
export DEBIAN_FRONTEND=noninteractive
apt-get install -y --no-install-recommends lightdm lightdm-gtk-greeter dbus-x11
install -D -o root -g root -m 0755 "$here/layout.py" /usr/local/sbin/sic-display-layout
install -D -o root -g root -m 0755 "$here/setup.sh" /usr/local/sbin/sic-display-setup
install -D -o root -g root -m 0644 "$here/lightdm.conf" /etc/lightdm/lightdm.conf.d/90-sic-display.conf
install -D -o root -g root -m 0644 "$here/vc4.conf" /etc/X11/xorg.conf.d/90-sic-vc4.conf
for unit in sic-display-layout.service sic-display-layout.timer; do
  install -D -o root -g root -m 0644 "$here/$unit" "/etc/systemd/system/$unit"
done
if [[ -f /etc/small-item-classifier/displaylink-enabled ]]; then
  install -D -o root -g root -m 0644 "$here/displaylink.conf" \
    /etc/systemd/system/lightdm.service.d/90-sic-displaylink.conf
fi
# Explicit Wants works regardless of whether the distro exposes an [Install]
# section or an existing display-manager.service alias.
systemctl add-wants graphical.target lightdm.service
systemctl enable sic-display-layout.timer
systemctl set-default graphical.target

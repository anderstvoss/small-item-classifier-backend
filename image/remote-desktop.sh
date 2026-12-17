#!/usr/bin/env bash
# Run as the dedicated unprivileged user; never open the CSI camera here.
set -euo pipefail
umask 077
touch "$XAUTHORITY"
xauth add "$DISPLAY" . "$(mcookie)"
Xtigervnc "$DISPLAY" -auth "$XAUTHORITY" -geometry 1600x900 -depth 24 \
  -rfbport 5901 -localhost yes -SecurityTypes None -nolisten tcp &
server=$!
cleanup() { kill "$server" 2>/dev/null || true; }
trap cleanup EXIT
trap 'exit 0' TERM INT
for ((i=0; i<100; i++)); do
  if xdpyinfo >/dev/null 2>&1; then break; fi
  kill -0 "$server" || exit 1
  sleep 0.1
done
xdpyinfo >/dev/null
xterm -title 'Classifier diagnostics' &
# Openbox autostart launches the integrated operational monitor.
dbus-launch --exit-with-session openbox-session &
wm=$!
# A failed X server or window manager must restart the entire session.
wait -n "$server" "$wm"
exit 1

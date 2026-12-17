#!/bin/sh
# Run as the locally authorized ADB host user (never root).
set -eu
: "${SIC_ANDROID_USB_SERIAL:?Set the authorized phone serial in the environment}"
ADB="${ADB:-/usr/bin/adb}"
PORT=8765
while :; do
    serial=$("$ADB" -d get-serialno 2>/dev/null || true)
    if [ "$serial" = "$SIC_ANDROID_USB_SERIAL" ]; then
        if ! "$ADB" -d reverse --list 2>/dev/null | grep -Eq '(^|[[:space:]])tcp:8765[[:space:]]+tcp:8765([[:space:]]|$)'; then
            # Never replace somebody else's conflicting mapping.
            "$ADB" -d reverse --no-rebind "tcp:$PORT" "tcp:$PORT" || true
        fi
    fi
    sleep 3
done

# Android communication: Ethernet or direct USB

Select IP / Ethernet or Direct USB (ADB) in the Android Connect dialog.
Both use the same API, control commands, preview images and history.
Direct USB is the default and connects without a token on the trusted offline setup.
Ethernet requires a token; the selection persists, but the token does not. Switching clears
cached state; writes require a fresh state read. No automatic transport
fallback or replay of writes. A command already in flight can complete on
the old transport; verify state before repeating it.

## Physical connections

- Ethernet: phone USB-C Ethernet adapter to Pi Ethernet port. Static phone
  10.77.0.1/30; Pi 10.77.0.2. Existing configuration remains unchanged.
- USB: Pi USB-A host to Android USB-C peripheral, using a data-capable cable.
  Enable Android Developer options and USB debugging. No USB Ethernet
  adapter, USB tethering, Wi-Fi, phone root, or Android Open Accessory
  implementation is required. The transport is HTTP over ADB reverse,
  not a native USB bulk/accessory protocol. Debugging authorization is
  required and grants the trusted Pi host broad ADB access to the phone.
  Do not authorize an untrusted host. Charging depends on the phone and
  the Pi's USB power budget; this is not a USB-PD fast charger.

## Pi setup (existing image)

Deploy this branch once at a safe idle point using the normal SSH updater.
Follow android-dev-api.md for the token and staging directory. Replace the
gateway unit with the current dual-transport unit and restart:

    sudo systemctl daemon-reload
    sudo systemctl restart sic-android-gateway

The gateway listens on 127.0.0.1:8765 and, when the static address is
available, 10.77.0.2:8765. It never binds a wildcard address. Both listeners
share one serialized request loop and one development API instance.
USB can work even if Ethernet is absent at startup. The supplied service enables
`--usb-no-token` for the loopback listener only; Ethernet still requires the token
and expected peer. USB requests use the fixed non-secret header `X-SIC-USB: 1`.
This is not authentication of the phone or application: any local process or
phone app that can reach the reverse mapping can issue commands. Use only a
trusted dedicated offline phone and host. Never forward this listener to a LAN.
Remove `--usb-no-token` to require tokens again (the new app then needs a
compatible token-authenticated client for USB).

Install ADB on the Pi once (Debian/Raspberry Pi OS):

    sudo apt-get install adb android-sdk-platform-tools-common

If the local Pi operator needs USB device access, use the distribution
udev rules and plugdev membership (log out/in after changing groups).
Run ADB as the normal Pi operator, not root. Plug in the phone, unlock it,
accept the Pi host's USB debugging fingerprint, and run:

    adb -d devices -l
    adb -d get-serialno
    adb -d reverse --no-rebind tcp:8765 tcp:8765
    adb -d reverse --list

The phone connects to http://127.0.0.1:8765; ADB forwards the connection
to Pi localhost:8765 across USB. If the link disappears, re-run the
reverse command or enable the optional reconnect helper below.
If a different mapping owns the port, remove it explicitly only after
confirming it is not needed.

## Optional automatic USB reconnect

Copy scripts/sic-android-usb-link.sh to /usr/local/bin/sic-android-usb-link
and image/rootfs-overlay/etc/systemd/system/sic-android-usb-link.service
to /etc/systemd/system/ (root-owned, 0644 is sufficient). The supplied unit
runs as pi; adjust User if the locally authorized ADB account differs.
Set /etc/small-item-classifier/android-usb.env (root-owned, mode 0600):

    SIC_ANDROID_USB_SERIAL=YOUR_PHONE_SERIAL

Use the serial printed by adb -d get-serialno. The helper only attempts
reverse for one connected USB device matching the configured serial;
it refuses to replace conflicting mappings, never enables TCP ADB,
never scans network devices, and does not authorize new phones.
It uses the same operator ADB keys as the manual setup.

    sudo systemctl daemon-reload
    sudo systemctl enable --now sic-android-usb-link
    sudo systemctl status sic-android-usb-link

Unplugging/replugging should restore the mapping after Android recognizes
and authorizes the USB device. Some phones require unlocking or reapproval.
Stop the helper before manually removing the mapping:

    sudo systemctl disable --now sic-android-usb-link
    adb -d reverse --remove tcp:8765

Install APK updates directly from the Pi using adb -d install -r FILE.apk.
If a workstation previously controlled the phone over USB, the Pi host
must be authorized separately. Do not expose ADB's host server or adbd
over TCP; use a trusted dedicated phone and Pi. Disable USB debugging and
revoke the Pi authorization when no longer required.

## Verification

With motors disconnected, verify both transports show the same boot ID,
profile, live image, history and capabilities. Test token rejection, USB
unplug/replug, Ethernet absent at Pi boot, mode switching, ambiguous
command timeout, and ADB authorization denial. Test USB link after phone
and Pi reboot. Measure UART latency under both transports. The automated
Python regression verifies opt-in tokenless localhost, rejection of browser-origin requests,
and rejection of tokenless Ethernet configuration; physical USB
enumeration and phone reconnect require hardware acceptance.

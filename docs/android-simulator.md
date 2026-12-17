# Desktop appliance simulator

The simulator runs the Android appliance API on Windows x64, Linux x86-64
and Linux ARM64 with Python 3.11+. No Pi, ESP32, serial device, real camera,
root, or Raspberry Pi dependencies are needed. It uses the same gateway,
profile validators, inference algorithms, lighting state, injection queue,
history writer and development API as the appliance. It is a behavioral
simulation, not an electrical/mechanical model or MCU firmware emulator.

## Install and run

From the repository checkout, use a Python virtual environment:

    python -m pip install -e .
    small-item-simulator

On Linux install the distribution's python3-tk and adb packages if absent.
On Windows install Google Android SDK Platform-Tools and a USB device driver
if needed, and add adb.exe to PATH; alternatively use --adb PATH. On ARM64
Linux use the distribution-provided ARM64 adb (Google's Linux platform-tools
archive may not provide a native ARM64 executable). Tk is included in common
Windows CPython installations. The simulator itself works headless without Tk.
OpenCV/NumPy wheels must be available for the chosen architecture and Python.

Download the latest classifier-operator-debug-apk ZIP from the Android
operator workflow and extract app-debug.apk, or [build the APK locally with Gradle](android-operator.md#local-build-on-debian-arm64).

1. Plug the phone into the workstation with a data cable, enable USB
   debugging and authorize the workstation's fingerprint on the phone.
2. Click Discover, select the authorized device (unauthorized/offline devices
   are shown but cannot connect), Browse APK, then Install APK + connect.
   For an already installed app use Connect installed app.
3. The simulator runs adb install -r, verifies the installed package,
   sets and verifies adb reverse tcp:8765 tcp:8765, and launches the app.
   The app defaults to Direct USB and connects automatically without a token.
   If a previous Ethernet selection was saved, select Direct USB in Connect.
   If `INSTALL_FAILED_UPDATE_INCOMPATIBLE` is reported when switching from CI
   to local builds, Android rejected a different signing key. Explicitly run
   `adb -s PHONE_SERIAL uninstall org.smallitem.operator` only if clearing
   the existing app settings is acceptable. Retry installation afterward;
   preserve the local debug keystore. The simulator never uninstalls an app.
4. The Android app should show SIMULATED in the profile/status. Use the
   desktop controls to trigger a sort, start/stop automated sorting, load
   a captured image (resized to 640x480), and inject/recover camera or UART faults.
   Reconnect after unplug using Connect installed app. No writes are
   automatically retried. Existing conflicting reverse mappings are refused.

For Ethernet testing without ADB, configure the workstation NIC as
10.77.0.2/30 and the phone Ethernet adapter as 10.77.0.1/30, then start
small-item-simulator --ethernet. Both listeners share the simulation;
the IP/Ethernet option in the phone uses the standard appliance IP.
Do not use this on a shared LAN. ADB is only needed for deployment/USB mode.

## Headless / scripted development

    small-item-simulator --list
    small-item-simulator --headless --serial PHONE_SERIAL --apk app-debug.apk
    small-item-simulator --headless --manual --data ./new-empty-sim-dir

The default state directory is a temporary directory deleted at exit. For
persistent outputs specify a new or empty dedicated directory with --data.
On a VM with a full `/tmp` tmpfs, create a home-directory temporary location
and export TMPDIR before starting Python or running tests; profile/model
staging requires 256 MiB of free space in addition to the data being saved.
For example:

    mkdir -p "$HOME/.local/android-build/tmp" "$HOME/102b/simulator-sessions"
    export TMPDIR="$HOME/.local/android-build/tmp"
    small-item-simulator --serial PHONE_SERIAL --apk android/app/build/outputs/apk/debug/app-debug.apk \\
        --data "$(mktemp -d "$HOME/102b/simulator-sessions/session.XXXXXX")"
The simulator never uses a real Pi runtime/dataset directory. An Ethernet/test token is
generated each run unless supplied with --token (for test automation only).
USB uses the loopback listener and a fixed non-secret `X-SIC-USB: 1` header.
Any local process or phone app with access to the reverse mapping can use it;
only authorize a trusted offline phone and host.
Default listen address is localhost, port 8765. An alternate --port is
mapped by ADB from device port 8765. Ethernet uses the standard port 8765.
Do not use a real appliance token for simulations.

For automated clients, send `X-SIC-USB: 1` on loopback or authenticate using the same bearer
header as the Pi. The simulator adds simulated:true to capabilities and
runtime state. GET /v1/dev/simulator exposes scenario state. POST to that
endpoint with one of:
- {"action":"sort"}: emulate MCU sorting request; injectable mode may
  wait for a pending class response.
- {"action":"auto","enabled":false}: pause automatic sort events.
- {"action":"fault","fault":"camera disconnected"} or "UART timeout";
  use empty fault string to recover.
- {"action":"synthetic"}: restore generated colored objects.
- {"action":"image","path":"input.jpg"}: use image in simulator dataset root.

This is the only extra simulator endpoint; all ordinary routes share the
production gateway. Profile apply and actual HSV/classical inference are
supported; optional ONNX needs the corresponding runtime dependency.
Network VLM inference is disabled. Simulated sort/heartbeat timing is not
physical UART or mechanical timing. The desktop can discover authorized
devices but cannot automatically approve Android debugging or bypass the
phone debugging prompt. ADB reverse uses the same trusted-device caveats as
the Pi implementation. Existing port mappings are not removed on exit.

CI covers simulator tests on Windows x64, Ubuntu x64 and ARM64 runners,
and the Android emulator workflow runs the actual APK against the simulator
over ADB reverse to capture live preview and history. Physical USB drivers,
permissions, actual phone hardware, and Tk desktop visual validation are
separate acceptance checks.

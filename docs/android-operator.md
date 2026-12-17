# Native Android operator (experimental)
 
An ADB-installable Java Android app (API 26+, target 34) for a landscape phone.
It uses the service's existing runtime socket and snapshots through a separate,
opt-in gateway, not RDP or a browser. The default view is 60% live camera and
40% scrollable output history, up to the service's 24 retained results. Image
eviction and dropped images are visible; this is not permanent archival storage.
Cyan is the inference crop; green is the object box on an exactly matched
preview revision. The live prediction is not a transmitted MCU output; the
history is the actual completed classification result. Not every backend
provides a bounding box.

## Pi setup (existing image, idle, motors disconnected)
 
Deploy this branch using the usual offline SSH updater. Ensure the existing
service publishes the control socket, state and preview in /run/small-item-classifier.
Use the existing direct Ethernet static setup (Pi 10.77.0.2/30, phone 10.77.0.1/30).
If the Android USB-C Ethernet adapter has no static IPv4 configuration UI, use
an adapter/OS that supports it or a separately reviewed DHCP configuration;
the app does not modify privileged Android network settings. ADB over USB
and the Ethernet adapter may need to be used sequentially.
 
On the Pi, generate a local token and run the gateway as classifier, not root:
 
    sudo -u classifier bash -c 'export SIC_ANDROID_TOKEN=$(python3 -c "import secrets; print(secrets.token_hex(32))"); printf "%s\n" "$SIC_ANDROID_TOKEN"; exec /opt/small-item-classifier/current/.venv/bin/python -m small_item_classifier.android_gateway'
 
Enter the displayed token on Android. Keep the gateway terminal open; stop it
with Ctrl-C. No listener is installed or enabled by default. The gateway is
limited to direct static Ethernet IPv4 and matching client IP; it requires
a bearer token for every request, forbids arbitrary file paths and proxies
only listed runtime actions. HTTP is **not encrypted**; token and commands
are visible to a network observer. Use a physically isolated cable, not a
shared network, and do not forward the port. No secrets are checked into Git.
A production deployment requires reviewed TLS or an authenticated tunnel,
a dedicated least-privilege service account, and firewall ingress restrictions.

## APK

Install JDK 17, Gradle 8.7 and Android SDK platform 34/build-tools 34.0.0.
From the repository root:

    gradle -p android :app:assembleDebug
    adb devices
    adb install -r android/app/build/outputs/apk/debug/app-debug.apk
 
Or obtain classifier-operator-debug-apk from the Android operator APK workflow
on the PR's Actions run (if successful); extract app-debug.apk and install.
A debug signing key is used; do not distribute as a production release.
No APK binary is checked into Git.

## Local build on Debian ARM64

Validated on Debian 13 ARM64 with OpenJDK 21, Gradle 8.7, SDK API 34,
build-tools 34.0.0 and Debian's native AAPT2. Use the distribution ADB
rather than the SDK platform-tools executable on this host.

    sudo apt install openjdk-21-jdk-headless aapt adb curl unzip python3-venv python3-tk
    mkdir -p "$HOME/.local/android-build/tmp" "$HOME/.local/opt" "$HOME/Android/Sdk/cmdline-tools"
    export JAVA_HOME=/usr/lib/jvm/java-21-openjdk-arm64
    export ANDROID_HOME="$HOME/Android/Sdk"
    export ANDROID_SDK_ROOT="$ANDROID_HOME"
    export TMPDIR="$HOME/.local/android-build/tmp"
    export JAVA_TOOL_OPTIONS="-Djava.io.tmpdir=$TMPDIR"
    export PATH="$JAVA_HOME/bin:$HOME/.local/opt/gradle-8.7/bin:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH"

One-time downloads (skip each if already installed):

    cd "$TMPDIR"
    curl -fL https://services.gradle.org/distributions/gradle-8.7-bin.zip -o gradle.zip
    unzip -q gradle.zip -d "$HOME/.local/opt"
    rm gradle.zip
    curl -fL https://dl.google.com/android/repository/commandlinetools-linux-13114758_latest.zip -o android-tools.zip
    unzip -q android-tools.zip
    mv cmdline-tools "$ANDROID_HOME/cmdline-tools/latest"
    rm android-tools.zip
    sdkmanager --sdk_root="$ANDROID_HOME" "platforms;android-34" "build-tools;34.0.0"

Review and accept the required SDK license when prompted. From the repository
root, build using the native resource compiler:

    gradle -p android -Pandroid.aapt2FromMavenOverride=/usr/bin/aapt2 :app:assembleDebug

Once dependencies are cached, try adding `--offline`. The APK is written to
`android/app/build/outputs/apk/debug/app-debug.apk`. Preserve the local
`~/.android/debug.keystore` for incremental installs; CI APKs may have a
different signature. See [simulator setup](android-simulator.md) for ADB
deployment. The first observed native build completed in 21 seconds on the
ARM64 VM; no GitHub workflow or Pi update is necessary for local UI builds.

## Scope and parity

| Capability | Status |
|---|---|
| Landscape showcase, live preview, exact-revision detection and 24-result history | Implemented, hardware validation pending |
| Automated/Override (injectable)/developer modes | Native mode controls and request-bound Override grid |
| Active profile, classifier/backend, ROI, rules, class map, lighting | Read active profile and edit JSON; apply requires explicit confirmation; read back manually |
| Queue/policy/fixed class, pending response, dataset annotation/manual/continuous capture | Runtime command templates; editable JSON |
| LED live control | Runtime command JSON (copy active profile config.lighting into a set_lighting message); no sliders |
| Training, local file/model import/export, visual crop/annotation drag, class/rule editors | Not implemented in Android |
 
All writes are explicit and go through existing runtime validation. Changing
class map acknowledgement requires explicitly setting ack_class_map_change
after verifying MCU bin mapping. A network timeout is unconfirmed; do not
automatically replay a write. The app is not an emergency stop or a replacement
for physical interlocks. Developer mode retains its existing behavior, separate
from automated sorting. Automated showcase preview has a 15-second lease
renewed by the app, at most two extra inferences per second. It never emits
a UART classification or changes execution mode. Normal preview resumes
after expiry. CPU/UART latency must be measured on the Pi.

## Acceptance checks
1. Build APK, install via ADB, verify landscape layout and scrolling at
   representative 6-inch phone resolution.
2. Verify token rejection, direct Ethernet only, unplug/replug, gateway and
   runtime restart; no stale live frame.
3. With motors disconnected, compare every runtime control response against
   desktop operator and verify physical class map acknowledgement.
4. Run simulated C/P or hardware UART with motors disconnected, check exact
   preview overlay and history ordering; compare MCU latency/heartbeat with
   showcase disabled/enabled. Stop on unacceptable jitter.
5. Verify developer mode and showcase never cause unsolicited UART class bytes;
   verify lease expiry on disconnect and runtime state recovery.
6. Finish visual controls and training parity before considering this a
   complete desktop GUI replacement.

## Dual transport

The app defaults to direct USB (ADB reverse), without token entry. IP/Ethernet remains available in Connect and requires the token. See [Android transports](android-transports.md) for configuration and the optional reconnect service. The existing Ethernet-only manual launch remains supported; the systemd gateway uses both listeners and enables tokenless USB only on loopback. Use a trusted offline phone and host; local apps with access to the reverse mapping can issue commands.


### Override (manual sorting)

Open the Override tab, confirm Enable Override while the mechanism is idle, and
wait for an ESP32 classification request. The left pane shows the live camera
or the held request frame; the right pane displays class IDs and labels read
from the active profile, including class 0 (reject). Tap one class to answer the
current request. The grid is disabled until the next request and when the
connection, held frame or class map is unavailable. No write is automatically
retried or queued. Existing fixed-class and queued injections must be cleared
in Controls before entering manual-only operation. Other clients must not
change those settings during Override.

Changing tabs does not change the execution mode. Confirm Return to Automated
when the mechanism is idle and no request is pending. The ESP32 serial monitor
remains visible. The existing service injection timeout still applies (default
2 seconds unless configured differently); an unanswered request uses the
existing reject response. Configure matching Pi and MCU deadlines for human
selection before hardware use.

The simulator supports this workflow without Pi hardware: switch to Override,
issue a simulated sort request via the simulator controls, then select a tile.
The Android instrumentation test exercises this path and captures override.png.

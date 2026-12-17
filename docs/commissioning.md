# Hardware commissioning with minimal feedback

The Pi starts the UART diagnostic service **before** attempting to initialize
the camera. The MCU can therefore receive `initializing` and `error`
messages even when the CSI camera is missing. The service automatically
retries initialization every five seconds and only emits `ready` and
`heartbeat state=ready` when the sensor and classifier are operational.

## First flash

1. Build the unvalidated image locally (see `image/README.md`), verify
   the output checksum, decompress and flash.
2. Attach Pi Camera Module 2 via 15-pin CSI connector; connect 3.3 V
   UART crossed TX/RX and common ground using the generated wiring guide.
3. Connect the 12-pixel WS2812B ring on GPIO10/SPI0 MOSI via a
   5 V AHCT level shifter. Power LEDs from a correctly rated 5 V rail
   with common ground; validate `/dev/spidev0.0` and the selected RGB
   profile. See `docs/lighting.md`.
4. Confirm a safe always-powered 5 V Pi rail. Keep motors disabled until
   the MCU handshake and test classification pass.
5. Flash the matching MCU reference firmware. It prints class results and
   does **not** actuate motors or automatically pulse power-control GPIO.
6. If startup fails, connect a monitor/Openbox or SSH and use:

```bash
sudo systemctl status small-item-classifier small-item-boot-ok --no-pager
journalctl -u small-item-classifier -b -n 100 --no-pager
/opt/classifier-venv/bin/small-item-diagnose --json --probe-camera
rpicam-hello --list-cameras
```

A diagnostic report contains serial device access, camera discovery
availability, GPIO device presence, classifier version, and an offline
**synthetic-image** pipeline smoke test. No physical sorting accuracy
claim is made by that test.

## UART diagnostics extension (protocol v1)

All requests contain a positive signed 31-bit `seq`, use newline-delimited
JSON, and are bounded to 512 bytes, including newline.

```json
{"type":"hello","seq":1}
{"type":"initializing","v":1,"seq":1,"state":"retrying","boot_id":"e1a8c111"}
{"type":"status","seq":2}
{"type":"status","v":1,"seq":2,"ready":false,"backend":"localized_hsv","error":"camera_failure","boot_id":"e1a8c111"}
{"type":"self_test","seq":3}
{"type":"self_test","v":1,"seq":3,"ok":true,"class_id":1,"expected_class_id":1,"backend":"localized_hsv"}
```

The `self_test` command exercises a known red synthetic image through the
active classifier. It can execute with the camera absent and does not drive
motors. A future model with no red class only runs a structural smoke test.
A successful self-test must never override failed camera health monitoring.

Responses `ready` and `heartbeat` retain their v1 semantics.
Classification results now include `boot_id`, allowing the MCU to verify
the session of every result. The MCU must still enforce sequence ID,
deadline and class mapping before actuation.

On camera initialization failure, the service keeps UART alive and repeats
initialization every 5 seconds. It emits a structured `error` and
`initializing` status, logs a full traceback to journald, and never emits
a healthy heartbeat while the camera is unavailable. The systemd service
itself is considered started after UART initialization, not camera health,
so `TimeoutStartSec` does not repeatedly kill its diagnostic interface.

## Class-to-bin map identity

The Pi additionally includes a 12-character `class_map_id` in READY,
HEARTBEAT, STATUS and RESULT. It is the first 12 hexadecimal digits of the
SHA-256 of the sorted JSON `[[class_id, label], ...]` pairs. This guards
against accidentally sending the correct numerical class ID to the wrong
physical destination after a model or configuration update.

The MCU library can require the matching ID before enabling a machine's
sorting state. A changed hue center does not change the map ID; changing a
class label or numeric ID does. It is a compatibility fingerprint, not a
cryptographic authenticator.

## Pi 4 missing UART alias

If the service fails opening /dev/serial0, check:

```sh
ls -l /dev/serial* /dev/ttyAMA* /dev/ttyS* 2>/dev/null
sudo pinctrl get 14-15
tr -d '\000' < /proc/device-tree/aliases/serial0; echo
readlink -f /sys/class/tty/ttyAMA0/device/of_node
```

On the supported Pi 4 with disable-bt, GPIO14/15 must be TXD0/RXD0 and
both device-tree paths must refer to the same UART. The image now ships
a udev rule. On an existing deployment, with motors idle, run from a
trusted updated checkout:

```sh
sudo bash scripts/install-uart-alias.sh
sudo systemctl reset-failed small-item-classifier
sudo systemctl restart small-item-classifier
journalctl -u small-item-classifier -f
```

Do not add the rule to a different UART configuration. If a native
installation was done before enabling the UART, run the migration after
configuring firmware and rebooting. See [physical bench evidence](uart-hardware-validation.md)
and the [Arduino example](../mcu/examples/PiClassifierUART/PiClassifierUART.ino).

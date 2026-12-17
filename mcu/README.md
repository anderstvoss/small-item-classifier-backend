# Shared C++ Pi classifier client (protocol v1)

This module is **independent of any sorting-machine firmware or external
repository**. It owns UART framing, JSON decoding, HELLO/READY handshake,
session tracking, classification request/response correlation, liveness
timeouts, and fault notifications. It has **no motor drivers, motor state
machine, or callbacks that actuate hardware**.

## What receives/sends a message

Pi sends one UTF-8 JSON object terminated by LF (0x0A); max 512 bytes
**including LF**. The ESP32/RP2040 hardware UART is configured 115200 8-N-1,
crossed TX/RX, 3.3 V logic, shared ground. The pin mappings are generated
from `configs/hardware.json` and `tools/render_hardware.py`.

1. `ByteStream::available()` checks the RX FIFO; the adapter (Arduino
   HardwareSerial or native simulator) supplies `readByte()`. No custom ISR.
2. `Client::poll(millis())` consumes at most 256 bytes per call, storing
   until newline; long lines are discarded **through** the next newline.
3. ArduinoJson 7.4.3 decodes the complete JSON document; malformed JSON,
   wrong `v`, invalid numeric fields, stale sequence IDs and invalid scores
   cannot become a classification event. Unknown keys are ignored.
4. A valid READY contains `boot_id`. HEARTBEAT must match this session.
   For RESULT, `seq` must match the outstanding request. A `boot_id` in
   RESULT is also checked when provided (the current Pi v1 implementation
   does not emit it on RESULT).
5. The client emits a typed event or an optional one-shot result via
   `takeResult()`, and the **calling application** decides the next state.

Example wire exchange:

```json
{"type":"hello","seq":1}
{"type":"ready","v":1,"seq":1,"boot_id":"a13e210b"}
{"type":"heartbeat","v":1,"boot_id":"a13e210b","state":"ready"}
{"type":"classify","seq":2}
{"type":"result","v":1,"seq":2,"class_id":1,"label":"red","score":0.93,"latency_ms":1.8}
```

No Base64, additional binary decoder, compression or framing checksum is
required. JSON provides the application-level record. A CRC is not necessary
on the initial short, local UART cable (hardware UART already detects some
framing errors), although noise/error-rate testing may motivate a checksum
or retransmission in a future protocol revision.

## Integrate into another C++ finite-state machine

```cpp
class UartAdapter : public sic::ByteStream {
  // Implement available(), readByte(), writeBytes() for your RTOS/HAL.
};

sic::Client classifier(adapter);

// In the existing main loop or scheduler, never from a motor ISR:
classifier.setBootOk(read_pi_boot_ok_gpio(), monotonic_ms());
classifier.poll(monotonic_ms());

// When inspection is mechanically ready:
if (classifier.ready())
  classifier.requestClassification(monotonic_ms(), 750);

// Optional callback interface instead of polling:
classifier.setObserver(on_classifier_event, user_context);
// EventKind::Result: apply your own class-to-bin mapping after checking classId,
// EventKind::Fault: enter your own safe/reject state,
// EventKind::Ready: your state machine may exit its PI_INITIALIZING state.
```

Choose **either** the callback or `takeResult()` for performing an action:
receiving the same result through both must not cause two motor commands.
Never execute a class result on `classId==0`, expired request, bad session
or missing heartbeat. A Pi process can restart without BOOT_OK dropping;
the handshake/session logic handles the new READY identifier.

## Board builds

From the repo root (PlatformIO installed):

```bash
pio run -d mcu -e feather_esp32_v2
pio run -d mcu -e pico_rp2040
pio run -d mcu -e feather_rp2040
```

The GitHub Actions firmware matrix cross-compiles these three targets and
verifies that a firmware image or ELF exists, printing SHA-256 checksums to
the workflow log. **CI does not upload firmware artifacts** to avoid
consuming Actions artifact storage; build files remain available from
the local `mcu/.pio/build/<board>/` directory after running PlatformIO.

ESP32 Feather V2 defaults to RX GPIO7 / TX GPIO8; Pico and Feather RP2040
to UART0 RX GP1 / TX GP0. BOOT_OK, wake and shutdown follow the generated
wiring guide. Wake/shutdown outputs are **high impedance by default**, not
pulsed automatically by the demo. Application-managed short open-drain
LOW pulses are required for controlling the Pi's halt/wake.

The demonstration firmware polls BOOT_OK, prints diagnostic events to USB
serial and requests a classification every three seconds. No motor-control
pins are initialized or actuated. It is a reference client for an eventual
state-machine integration, not a sorter motor controller.

## Native hardware abstraction simulator (CI, no physical board)

```bash
cmake -S mcu -B /tmp/sic-mcu-build
cmake --build /tmp/sic-mcu-build --parallel
ctest --test-dir /tmp/sic-mcu-build --output-on-failure
SIC_MCU_PEER=/tmp/sic-mcu-build/pi_mcu_peer python -m pytest -q mcu/tests/test_pty_integration.py
```

`uart_hardware_sim` models a byte FIFO UART, GPIO boot status and a
monotonic wrap-safe timer. It feeds valid/malformed frames and exercises the
real C++ parser, state transitions, timeouts, fault recovery and sequence
matching. The separate PTY integration test connects the compiled C++ MCU
client to the **actual Python classifier runtime** with image replay, across
a Linux pseudo-terminal pair.

This is a **functional peripheral simulation**, not RP2040/ESP32 CPU
instruction-set emulation, and it does not validate real electrical levels,
power control, peripherals or flash/bootloader behavior. PlatformIO cross
compilation is checked independently in CI.

## Design boundary

The only cross-platform interface is `sic::ByteStream`, `Client::poll`,
`Client::setBootOk`, `Client::requestClassification`, `Client::setObserver`
and `Client::takeResult`. All I/O and clocks are injected, so this code
can be embedded in a FreeRTOS task, bare-metal Pico loop or application
finite-state machine without importing this project's example `main.cpp`.

## Optional class-to-bin map lock

When the Pi commissioning protocol is enabled, READY, HEARTBEAT and RESULT
can carry `class_map_id`: the first 12 hexadecimal SHA-256 characters of
the canonical sorted `[class_id, label]` pairs. This changes when a
classification ID is reassigned to a different label, but not when HSV
thresholds are recalibrated.

```cpp
classifier.requireClassMap("0123456789ab");  // replace with actual Pi status ID
```

If an expected map is configured, a missing or different READY map prevents
readiness and an absent or different result map is discarded. Without an
explicit map requirement, legacy v1 Pi firmware remains compatible. The
initial LED demo does not configure a required mapping because it never
actuates motors; any sorting controller SHOULD set one.

The fingerprint is a compatibility guard, not authentication or an integrity
signature. A class ID also needs a machine-specific, explicitly configured
destination mapping in the consuming state machine.

## Diagnostics on a camera-less first boot

The library also supports `client.requestStatus()` and
`client.requestSelfTest()` after BOOT_OK is asserted, before camera READY.
Each request has its own sequence number. STATUS produces an
`EventKind::Status` callback with `event.ok = camera_ready` and a bounded
`event.detail` error description. SELF_TEST produces
`EventKind::SelfTest` with `event.ok` and a synthetic classification ID.
Unsupported diagnostic requests from older Pi images produce a
`StartupError` event, without enabling motors.

The shipped demo requests both once per boot and prints the results over
USB serial. A self-test success **does not** imply camera readiness; actual
sorting still depends on READY, healthy HEARTBEAT, a valid class-map ID,
and an in-deadline classification RESULT.

## Arduino IDE bench example (Feather ESP32 V2)

Open [PiClassifierUART.ino](examples/PiClassifierUART/PiClassifierUART.ino)
in Arduino IDE, choose Adafruit Feather ESP32 V2 and install ArduinoJson
7.4.3 from Library Manager. Connect GPIO7 RX to Pi GPIO14, GPIO8 TX to Pi
GPIO15, and common ground (3.3 V logic). Open Serial Monitor at 115200.
Optional BOOT_OK GPIO27 is disabled by default for three-wire testing.
Commands: h help, p ping, s status, t synthetic self-test, c classify,
a toggle automatic classification every three seconds. No motors or power
pulses. This preserves the standalone commissioning sketch used on the
bench; the shared ClassifierLink remains the intended production API.
See [bench observations](../docs/uart-hardware-validation.md).

## Lightweight byte-UART Arduino test sketch

The [PiClassifierByteUART template](examples/PiClassifierByteUART/PiClassifierByteUART.ino)
uses only Arduino-ESP32's built-in Serial1 API; no ArduinoJson dependency.
It pings, classifies, waits five seconds to simulate handling, and repeats.
See [Pi byte mode](../docs/byte-uart.md) and enable `serial.protocol: byte`
in the Pi config. The existing JSON firmware remains the default.

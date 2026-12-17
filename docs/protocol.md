# Pi ↔ MCU integration: version 1

This document describes the optional JSON/LF protocol. Pi installations default to the [single-byte protocol](byte-uart.md); explicitly configure `serial.protocol: json` to use the interface below.

## Electrical signals (BCM / 40-pin header)

| Signal | Pi BCM | Header | Direction | Electrical requirement |
|---|---:|---:|---|---|
| UART_TX | 14 | 8 | Pi to MCU | 3.3 V |
| UART_RX | 15 | 10 | MCU to Pi | 3.3 V |
| BOOT_OK (configurable) | 23 | 16 | Pi to MCU | Active high, MCU pull-down |
| PWR_ON | 3 | 5 | MCU to Pi | Short open-drain pulse LOW |
| PWR_OFF (configurable) | 17 | 11 | MCU to Pi | Short open-drain pulse LOW |
| GND | - | 6 | shared | Common reference |

See [generated pin wiring](generated-wiring.md) for the selected ESP32 V2 or RP2040 mapping and `configs/hardware.json` for build-time GPIO selection. Camera Module 2 uses the independent 15-pin CSI ribbon port.\n\n**No 5 V logic at the header.** PWR_ON (GPIO3) wakes a halted Pi 4 when
EEPROM `WAKE_ON_GPIO=1`; no extra GPIO Linux handler is necessary. PWR_OFF
(GPIO17) is configured with the `gpio-shutdown` device tree overlay, generating
KEY_POWER and a graceful shutdown. Keep open-drain outputs released when idle.
Never use `gpio-poweroff` with this GPIO3-wake configuration.

BOOT_OK is owned by a small independent systemd GPIO-holder process after basic
Linux user-session startup. It does **not** indicate camera/model readiness.
The Pi then opens the UART, camera and selected classifier; sends READY only
after initialization and regularly sends HEARTBEAT thereafter.

## UART framing

- Full-duplex 115200 baud, 8-N-1, shared ground, /dev/serial0.
- One UTF-8 JSON object, terminated by LF (0x0A), maximum 512 bytes including LF.
- Protocol version `v:1`; reserved class `class_id:0` means UNKNOWN/reject.
- MCU sends requests with a nonnegative signed 31-bit `seq`. Pi echoes the
  same sequence in request-correlated replies.
- All MCU motor logic is local; Pi never asserts a motor drive GPIO.

Examples:

```json
{"type":"hello","seq":1}
{"type":"ready","v":1,"seq":1,"boot_id":"17ab24a9a417"}
{"type":"classify","seq":2}
{"type":"result","v":1,"seq":2,"class_id":3,"label":"yellow","score":0.91,"latency_ms":2.6}
{"type":"heartbeat","v":1,"boot_id":"17ab24a9a417","state":"ready"}
{"type":"ping","seq":3}
{"type":"pong","v":1,"seq":3}
```

On invalid requests Pi returns `{"type":"error","v":1,"code":"bad_request"}`.
A camera/inference failure returns `classifier_failure` with the sequence,
then causes the systemd-supervised process to exit and restart. Unsupported
commands (including UART shutdown) return `unsupported_command`.

The `score` is **backend-dependent**: HSV score is an uncalibrated hue-quality
heuristic, ONNX softmax is not necessarily calibrated, remote VLM scores are
zero/unknown. For actuation, configure an explicit allowlist of class IDs,
and treat UNKNOWN or timeout as reject.

## Optional color profile routing fields

When launched with `--profile <file.json>`, the classifier also emits
`routing_map_id` in READY, HEARTBEAT, STATUS and RESULT, and `bin_id` in
RESULT. These are optional additive JSON fields under protocol v1. Example:

```json
{"type":"result","v":1,"seq":2,"class_id":1,"label":"red","score":0.9,"latency_ms":2.3,"bin_id":2,"routing_map_id":"123456789abc"}
```

The fingerprint above is **illustrative**, not an actual profile hash.
The MCU must treat `bin_id` as an untrusted suggested logical destination:
verify the expected routing fingerprint and class-to-bin allowlist, response
sequence, current boot ID, heartbeat and motion interlocks before actuation.
Unknown class ID 0 and unmapped classes always resolve to the configured
reject bin; UART timeouts/errors and mismatched profiles must also reject
or stop. The desktop JSON bin ID is not a motor pin. Older MCU software
can ignore these optional fields and continue routing by class ID.

See [color profile editor and schema](color-sort-profiles.md).

## Suggested MCU state machine

1. OFF/HALTED: BOOT_OK low, UART not ready. Pulse GPIO3 low to wake the Pi.
2. BOOTING: Wait for BOOT_OK high (separate boot deadline, e.g. 60 s).
3. INITIALIZING: Wait for READY with the supported `v`, record `boot_id`.
4. READY: Require HEARTBEAT with the same `boot_id` at least once per 3 s.
5. REQUESTED: Issue `classify` with a fresh sequence; one request at a time.
6. RESULT: Match `seq`, current `boot_id` state and request deadline.
   Only then actuate; UNKNOWN and errors go to reject.
7. FAULT: Stop classification-dependent actuation. Ignore stale results;
   wait for new READY, confirm reboot ID or perform supervised recovery.

Implement heartbeat supervision with a nonblocking MCU monotonic timer, not
an ISR which does serial IO. Do not assume a 3-second timeout is appropriate
for future slow VLM calls; VLM classification should be isolated from the
real-time motor-control path.

The Pi currently captures the **next** frame when a UART request is handled.
If sorting hardware needs settling time, add an MCU-controlled trigger delay
before sending the request. Synchronization to a hardware strobe is future work.

# Default single-byte UART for ESP32

The Pi defaults to single-byte UART, including existing configurations that omit
`serial.protocol`. Set `serial.protocol: json` explicitly for the sequence-numbered
JSON/LF protocol in [protocol.md](protocol.md). Both ends must agree:
JSON and byte modes are deliberately not autodetected.

```yaml
serial:
  port: /dev/serial0
  baud: 115200
  protocol: byte
```

115200 baud, 8N1, 3.3 V, TX/RX crossed and common ground. Each message is a
single ASCII character, without LF or other framing.

| ESP32 to Pi | Meaning |
| --- | --- |
| `P` | Ping / readiness check |
| `C` | Capture the next frame and classify |

| Pi to ESP32 | Meaning |
| --- | --- |
| `K` | Pi camera/classifier ready (reply to `P`) |
| `E` | Not ready or classifier failure |
| `0` | Unknown / reject / retry class |
| `1` through `9` | Configured class ID |

In byte mode the Pi sends **no unsolicited READY, HEARTBEAT, or JSON**
messages; response to `P` indicates the classifier is operational.
The normal systemd watchdog, retry initialization, camera health checks and
GPIO boot indication remain operational. For class IDs above 9, use JSON.
Class IDs in `classifier.classes` (or a loaded color profile) must be 1–9
in byte mode and must match the ESP32's `classification` to dispensing-bin
mapping. ID 0 is reserved for unknown/reject.

## Host-side UART simulator

`python tools/mcu_sim.py --port /dev/ttyUSB0` defaults to byte mode and
sends P then C for each classification. It stops on errors or timeouts
rather than retrying an ambiguous request. Use `--protocol json` only
when the Pi is explicitly configured for JSON/LF. The native C++
ClassifierLink integration test also explicitly selects JSON.

## ESP32 template

Open [PiClassifierByteUART.ino](../mcu/examples/PiClassifierByteUART/PiClassifierByteUART.ino)
in Arduino IDE for an Adafruit Feather ESP32 V2. It cycles through
ping -> wait for K -> request C -> wait for digit -> **five-second simulated
sort delay** -> repeat. Error replies and timeouts retry ping without
actuating anything. The example does not require ArduinoJson.

**Limitation:** no sequence numbers or heartbeat supervision. Only one
outstanding request is supported. A late reply after a timeout can be mistaken
for a reply to a later request, so a timeout must be treated as an unsafe
communications fault when integrating real motors. Use the JSON protocol for
unambiguous stale-message rejection and supervised actuation.

## Interactive ESP32 bench test

Open [PiClassifierByteUARTInteractive.ino](../mcu/examples/PiClassifierByteUARTInteractive/PiClassifierByteUARTInteractive.ino)
for manual commissioning of the byte protocol on the Feather ESP32 V2.
No external libraries or actuator connections are required. Open the USB
Serial Monitor at 115200 baud; line endings are ignored. Use the same
three-wire connection and byte-mode Pi configuration described above.

| Console command | Action |
| --- | --- |
| `p` | Send P, wait up to 3 seconds for K/E |
| `c` | Send C, wait up to 60 seconds for a class digit/E |
| `a` | Toggle automatic ping/classify cycles, 5 seconds between cycles |
| `s` | Display request state and cumulative counters |
| `x` | Cancel the local request (does not cancel Pi work) |
| `r` | Reset local synchronization fault after clearing/restarting the peer |
| `!Z` | Send a raw printable byte other than P/C for negative testing |
| `h` | Help |

Each byte is logged in hex and printable ASCII, with reply latency in ms.
Use manual mode with the GUI's injectable execution mode: send p and wait
for K, then send c, choose a class in the GUI, and check the returned digit.
For automated classification, repeat with the live classifier and known
samples. Class 0 is a valid unknown/reject response, not a UART failure.

Timeout, cancellation, unsolicited bytes, mismatched responses and raw probes
latch a local synchronization fault and stop automatic requests. Clear or
restart the active Pi UART responder and ensure no old reply can arrive
before entering r, then ping again. The byte protocol cannot prove that a
reply belongs to the current request; local reset is an operator assertion,
not a wire-level synchronization handshake. A valid E reply terminates a
request and stops automatic mode without latching desynchronization.
Only one application should own the Pi UART at a time.

## GUI bench simulator

Launch `small-item-desktop --config configs/sprinkles.yaml` on the Pi
(or on another computer with a serial adapter), open the **Pi UART test**
tab, choose a serial port, and select a category from the **same class IDs
and labels used by the class editor/profile**. The list includes ID 0.
Edit class IDs in **Classes / output** or load the color profile to change the
available categories; the selected class is what the ESP32 receives.

Click **Connect**, then the GUI answers `P` with `K` and `C` with
the selected class digit. **Send selected class** also transmits one digit
manually for bench testing; send it only while the ESP32 expects a reply.
Disconnect after testing. The simulator does not use the live camera
classification result and never controls the sorter.

**Critical:** stop `small-item-classifier.service` (or any process holding
`/dev/serial0`) before connecting the GUI. Do not connect both programs
to the same serial port; otherwise they may race for input/output.
`sudo systemctl stop small-item-classifier` temporarily stops the headless
service; restart it after disconnecting.

The GUI mapping is editable/persisted using the existing YAML/profile
editor; the ESP32's labels are comments only. Its firmware physically
routes on the numeric class ID, which must be updated to match the Pi.

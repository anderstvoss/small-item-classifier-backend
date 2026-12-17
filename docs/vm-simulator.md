# Linux VM simulator and continuous production classification

Run from the checkout, in the desktop venv:

```bash
python -m tools.vm_simulator --profile configs/capture-replay/localized_hsv-generous.json
```

The simulator starts the real runtime using a private Linux PTY and a reloadable
640x480 image, then launches the normal operator GUI with private socket, state
and preview files. No camera, Pi GPIO, UART hardware or root permissions needed.
Select an image, press P (expect K) or C (expect class digit). In injectable
mode C waits for the normal operator input (30-second simulator timeout).
Developer mode responds E to C, as on hardware. One request at a time.
Closing the simulator terminates child processes and preserves captures and
UART logs under ~/.local/share/sic-vm-simulator/. Physical machine settings
and datasets are not used. Use --image to start with a particular capture.

In automated execution enter Production mode and choose **Classification stream**.
The service classifies preview frames at up to 5 Hz while this view renews a
five-second lease (local backends only). It skips preview inference when UART
input is already waiting, without writing UART, consuming injection labels, or incrementing sort history.
A dedicated JPEG and revision-matched result show the same captured frame.
Cyan: inference crop, green: accepted detected object, red: rejected foreground
component. Models with geometry guard can show guard bounds; no fabricated
bounding boxes. The last actual sort response to ESP32 is independent of the
preview prediction; ping does not overwrite it. Byte errors are displayed as E.
This extra inference is synchronous and may add latency to requests on Pi;
measure Pi latency before using on production hardware. The simulator does
not model camera exposure, UART electrical characteristics or mechanics.

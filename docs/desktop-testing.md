# Desktop classification test bench

The desktop application uses **exactly the same** `runtime.make_classifier` and
`runtime.classify_frame` paths as the Pi appliance. It replaces camera/UART
integration with a local, visual test bench. No GPIO, MCU, Pi Camera or
Raspberry Pi OS is needed. The desktop app does **not** send motor commands.

## Installation

Python 3.11+ is required. Use a Python installation with **Tkinter** available.
Tk is typically included with Windows/macOS Python installers; on Ubuntu or
Debian install `python3-tk` for the Python interpreter used by your venv.
Pillow is installed by the `desktop` extra. OpenCV's existing **headless**
wheel is intentional: the preview renders through Tk/Pillow, not
`cv2.imshow`; do not install a second, conflicting OpenCV GUI wheel.

On Linux/macOS:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop]'
python -m tkinter           # optional Tk smoke test
small-item-desktop --camera 0
```

On Windows PowerShell:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[desktop]"
small-item-desktop --camera 0
```

If the repo is not installed in editable mode, the console executable will
not be available; `python -m small_item_classifier.desktop` is equivalent.


## Windows Subsystem for Linux (WSL2)

The Tkinter GUI can run under **WSLg** on Windows 11 or Windows 10 build
19044+ with an updated **WSL 2** distro. WSL 1 does not support WSLg.
WSLg provides a GUI, **not Windows webcam device forwarding**.

### Setup and offline smoke test

From **Windows PowerShell**:

```powershell
wsl --list --verbose        # distro must be VERSION 2
wsl --update                # updates WSL/WSLg as required
wsl --shutdown              # restart WSL after updating
```

Then from **Ubuntu inside WSL**:

```bash
sudo apt update
sudo apt install -y python3-venv python3-tk libglib2.0-0 libgl1 v4l-utils usbutils
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop]'
small-item-desktop --diagnose  # works without GUI, display or camera
python -m tkinter              # should show a simple GUI window
small-item-desktop             # no camera opened at launch
```

The diagnostic command reports WSL detection, Tkinter module availability,
`DISPLAY` (Tk requires X11 through WSLg), and Linux `/dev/video*` nodes.
It does not open hardware or prove that a camera's drivers or permissions
work.

To test offline without a webcam:

```bash
small-item-desktop --image /mnt/c/Users/USERNAME/Pictures/sample.png
small-item-desktop --video /mnt/c/Users/USERNAME/Videos/recording.mp4
```

Windows `C:` paths are not Linux paths; use `/mnt/c/...` or convert
with `wslpath -u`. Keeping large datasets inside WSL's Linux filesystem
can improve disk throughput. Set the search ROI to **Full** or drag a
new ROI when using images larger than the Pi's 640x480 reference.

### Live camera and video paths

**Recommended:** run the desktop Python app **natively on Windows** for a
Windows-connected webcam. The same code runs there using the native Windows
camera backend. WSL does not automatically provide Linux `/dev/videoN`
nodes for Windows webcams. In particular, `--camera 0` is not guaranteed
to refer to Windows Camera 0.

**Advanced direct USB camera access:** if the webcam is a physical USB
device, Microsoft's `usbipd-win` can attach it to WSL 2, but forwarding
alone is insufficient. The Linux kernel also needs a working UVC/V4L2
driver. Some WSL kernels require additional drivers or a custom build
for this. Integrated laptop cameras may not be USB devices. This project
does **not** build or install custom WSL kernels.

For an intentionally attached USB device, follow the
[Microsoft USB setup guide](https://learn.microsoft.com/windows/wsl/connect-usb).
PowerShell (administrator for `bind`):

```powershell
usbipd list
usbipd bind --busid <YOUR-BUSID>
usbipd attach --wsl --busid <YOUR-BUSID>
```

The attach command normally does not require elevation after binding.
Inside WSL:

```bash
lsusb
ls -l /dev/video*
v4l2-ctl --list-devices
small-item-desktop --diagnose
small-item-desktop --camera 0  # only once a working V4L2 device exists
```

A device in `lsusb` without a corresponding working `/dev/video*`
is *not* a usable OpenCV webcam. While attached, it is not accessible
to native Windows programs. Return it via PowerShell
`usbipd detach --busid <YOUR-BUSID>`.

**Alternative live video:** the GUI now has an **Open stream** action,
and `--video` accepts explicit HTTP, HTTPS and RTSP streams. This works
with compatible network cameras or a Windows-side service that already
publishes webcam video:

```bash
small-item-desktop --video http://127.0.0.1:8080/stream.mjpg
small-item-desktop --video rtsp://camera.example/live
```

These are **example URLs**; no Windows camera stream server is bundled.
OpenCV requires a codec/container it can decode. When reaching a
Windows-hosted stream from WSL, the networking mode matters:
on Windows 11 22H2+ **mirrored networking**, Windows loopback
(`127.0.0.1`) can be reached from WSL. Under normal **NAT mode**,
WSL must connect to a Windows-host address, rather than Windows loopback;
a service bound only to `127.0.0.1` is usually not reachable via NAT.
See the [Microsoft WSL networking guide](https://learn.microsoft.com/windows/wsl/networking).
Do not expose unauthenticated camera video to the LAN. Stream URLs are
not printed in the app's source status, but command-line arguments
may still be visible to local processes.

### Troubleshooting

| Symptom | Resolution |
|---|---|
| `TclError`, no `DISPLAY` | Ensure WSL2/WSLg, run `wsl --update` and restart WSL; check `echo "$DISPLAY"` and `python -m tkinter` |
| `No module named tkinter` | Install `python3-tk` matching the active Python |
| No `/dev/video*` | Expected without a Linux camera/driver; use native Windows, local files, or a network stream |
| Camera in `lsusb` but not `/dev/video*` | USB/IP alone is insufficient; check kernel UVC/V4L2 support |
| OpenCV video capture fails | Check network reachability, permissions and supported codecs |
| `UNKNOWN` for a still image | Check ROI dimensions and HSV color calibration, independent of WSL |
| File path begins `C:` | Use `/mnt/c/` or `wslpath` |

References: [Microsoft WSLg](https://learn.microsoft.com/windows/wsl/tutorials/gui-apps),
[Microsoft USB/IP](https://learn.microsoft.com/windows/wsl/connect-usb),
[Microsoft WSL networking](https://learn.microsoft.com/windows/wsl/networking).


### Launch examples

```bash
small-item-desktop                              # open GUI, no camera started
small-item-desktop --camera 1
small-item-desktop --image samples/red.png
small-item-desktop --video videos/test.mp4
small-item-desktop --config configs/sprinkles.yaml --camera 0
```

Install `pip install -e '.[desktop,onnx]'` to use the ONNX backend with
`classifier.model` pointing at a locally trained/exported ONNX file.
All HSV/ONNX inference is local. The experimental remote VLM backend is
**intentionally blocked in the desktop app**, to prevent continuous camera
frames from being transmitted to a remote service inadvertently.

## GUI layout and operation

| Region | Controls and readouts |
|---|---|
| Top source bar | Webcam index, Start webcam, Open image/video, Stop, maximum processing FPS |
| Left preview | Camera/video/still-image view with yellow search ROI and green object bounding box |
| Below preview | Continuous classification toggle, Classify once, save raw frame, save labeled sample |
| Classification result | Class label/ID, backend score, inference latency, classifications per second |
| Recent history | Timestamp, class ID, label, quality score, latency |
| Detection tab | Backend, optional ONNX model path, ROI, HSV thresholds, morphology and object selection |
| Classes/output tab | Editable ID/label/hue table, CSV recording, score interpretation |

The **ROI is a search area**, not an object box. Drag a rectangle across the
video to set it; use **Full** to classify the entire frame. The initial
Pi default ROI `[120,80,400,320]` assumes 640x480 images. For arbitrary
desktop cameras, high-resolution videos or photos, set ROI to Full or draw a
new one. Invalid/out-of-frame ROI is reported as an inference error rather
than silently cropping to a different region.

For image inputs, continuous classification starts **off**; use **Classify
once** to run a single sample, or explicitly enable continuous mode. For
webcam or video, continuous mode defaults on. The requested FPS is a
maximum capture/inference loop rate, not a guaranteed throughput; slower
models run below the cap. Turn off continuous mode to keep the preview
running while manually triggering individual classifications.

**Apply settings** validates and applies all visible controls to the running
worker. On an invalid configuration, the previously working classifier
remains active. You can add, edit or remove classes in the second tab; then
click **Apply class mapping**. Use **Load YAML** and **Save YAML** to transfer
configuration between the desktop and Pi; hardware-only settings such as
PiCamera2 exposure/gain still require Pi calibration.

**Save frame** writes the most recently classified frame, if available
(otherwise the latest preview), without annotations. **Save labeled sample**
writes the classified RGB frame into `<chosen-root>/<predicted-label>/`,
using a UTC-generated filename. Verify these labels manually before using
images as training data: an automatically classified label is not ground
truth. **Record classification CSV** writes each processed result with UTC
time, frame number, score, latency and diagnostic JSON; recording can be
toggled off without stopping capture.

## Graphical color crop and bin configuration

Click **Color crop / bins / lighting…** in the desktop GUI to open a separate
camera-backed annotation dialog. It can draw rectangles, ellipses and
freeform polygons over the latest captured frame, set an expansion margin
and HSV rejection thresholds, edit color classes or sample hue directly
from the image, create/assign logical bins, and set the RGB lighting color, enabled
state and settling delay for the Pi's 12-pixel WS2812B camera ring on
the **Lighting** tab. All settings save in the same JSON sorting profile.
The color swatch is a preview only; desktop frames are not relit and no
physical LED is driven. Press **Validate / Test
current image** to classify the latest source frame with the same
`localized_hsv` pipeline as the Pi, displaying the prediction, routing
decision, detected object and rejection diagnostics. The test cannot run
without a current frame, and a size mismatch is reported rather than
silently rescaling the crop. Profiles save to **JSON**, separately from
legacy YAML camera/device settings; use `--profile my-profile.json` to
load at startup. Unmapped classes/UNKNOWN resolve to Reject.

Full walkthrough, JSON schema, safety model and headless tests:
[Color sorting profiles](color-sort-profiles.md).

## Diagnostic interpretation

The default `localized_hsv` backend segments saturated pixels, rejects
implausible objects, selects a dominant connected component and assigns a
class from hue distance. The preview shows the configured search ROI and
detected bounding box (when present). The JSON panel reports useful
diagnostics such as `candidate_count`, `foreground_pixels`,
`mean_hue`, `concentration`, `bbox` and rejection `reason`.

**HSV score is a heuristic quality score, not a calibrated probability.**
The ONNX backend computes softmax class confidence based on the chosen
trained model and still needs calibration for probabilistic interpretation.
Neither value establishes physical sorting accuracy on the Pi.

This desktop application is a **source development runner**, not a bundled
Windows `.exe`/macOS `.app`. It requires a working local Python/Tk
installation and source checkout. Camera access and decoding depend on the
OS/OpenCV backend. Running the GUI on a headless CI machine is unsupported;
`tests/test_desktop_core.py` validates the capture and inference components
without a window or camera.

## Testing

```bash
python -m pip install -e '.[dev,desktop]'
python -m pytest -q tests/test_desktop_core.py
python -m pytest -q
```

A passing synthetic-image test only verifies software consistency; physically
validate camera channel order, lighting, class hue centers, false rejects and
held-out classification accuracy on each target optical setup.


## Pi home-directory launchers

New Pi images install three executable scripts into the existing `pi` home
and `/etc/skel` (for accounts created later). On a previously flashed Pi,
the hardware migration installs the same scripts. To install only the
launchers, run the following as the logged-in user from a trusted checkout:

```bash
bash image/rootfs-overlay/usr/local/libexec/sic-install-gui-launchers
```

Existing files are preserved. In an xrdp or local Openbox terminal:

- `~/start-classifier-gui.sh`: machine-configured camera for manual testing.
- `~/start-classifier-lighting.sh`: same camera, with opt-in physical LED controls
  (requires the updated application and access to the SPI device).
- `~/start-classifier-monitor.sh`: operational snapshot viewer (leave runtime
  running; the user needs read access to the service snapshots).

For live-camera or lighting mode, make the machinery safe, then explicitly
run `sudo systemctl stop small-item-classifier` before launching. Close the
GUI before restarting the runtime. The launchers never stop/start system
services or elevate GUI privileges. All resolve the active release via
`/opt/small-item-classifier/current`, so application upgrades do not require
rewriting the launchers. The lighting launcher only exposes controls; apply
the configured RGB explicitly in the GUI.

## Single-byte UART simulation from the GUI

The **Pi UART test** tab can explicitly connect to a serial port and answer
ESP32 `P` and `C` requests with `K` and the selected class digit. Its menu
uses the class IDs and labels from the existing **Classes / output** editor or
loaded color-sorting profile. For bench tests, **Send selected class now**
transmits one ASCII digit without waiting for a request. Stop the headless
classifier service before connecting the GUI. See [byte UART guide](byte-uart.md).

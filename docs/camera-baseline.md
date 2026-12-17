# Camera baseline decision — 2026-11-18

**Decision:** Use stock 64-bit Raspberry Pi OS Trixie on Raspberry Pi 4B,
native Git installer, Openbox/xrdp or SSH, and USB UVC camera for development
and integration. Keep CSI/Picamera2 optional; defer CSI repair independently.

## Bench evidence (operator reported)

| Test | Result |
|---|---|
| Pi 4B Rev 1.1, Trixie, kernel 6.18.50+rpt-rpi-v8 | Boot and SSH work. libcamera 0.7.2+rpt20260817 found no CSI camera. |
| UC-346 Rev C, P5V04A/SUNNY flex, consistent with OV5647 | IMX219 overlay probe -121; OV5647 overlay loads, chip ID probe -5. |
| OV5647 power test | CAM_GPIO high, regulator use count 1, 200 ms startup delay, empty CSI I2C scan; direct 0x36 chip ID register 0x300a read failed Remote I/O error. |
| 2019-09-26 Raspbian Buster Lite, 4.19.75-v7l+ | MMAL enabled; supported=1 detected=0; raspistill camera component creation failed. |
| USB HD Web Camera 05a3:9331 | Initial disconnect and descriptor error -32; UVC loaded; gamma/gain controls disabled. Later /dev/video0 and /dev/video1 registered; webcam works in classifier GUI. |

Both CSI stacks failed before application capture, strongly favoring a
hardware/connection/power problem over a software regression. Specific faulty
component is unknown; board supply and cable continuity were not measured.
USB long-run stability remains unverified. Buster is unsupported and not a
deployment option. Repair CSI by cable/camera/Pi swap or electrical tests.

## Development and runtime configuration

Fresh native installs seed configs/sprinkles.yaml with the observed stable
capture link (not the metadata node):

```yaml
camera:
  backend: usb
  device: /dev/v4l/by-id/usb-HD_Web_Camera_HD_Web_Camera_Ucamera001-video-index0
  width: 640
  height: 480
  fps: 30
  pixel_format: null
  exposure_us: null
  analogue_gain: null
  colour_gains: null
```

Check v4l2-ctl --list-devices and ls -l /dev/v4l/by-id/. For another webcam
replace the link or explicitly set an index or /dev/videoN; no automatic
fallback. FOURCC and FPS requests are best effort; frame dimensions must match
the configured ROI. V4L2 exposure, gain and white balance are device-dependent.
The USB adapter converts BGR to RGB. Configure CSI-specific controls only in
CSI mode. For existing installs, edit the preserved local YAML; old configs
without backend continue selecting Picamera2. To revert to CSI, set backend
to picamera2. Use the same camera settings for GUI and headless runtime:

```bash
/opt/small-item-classifier/current/.venv/bin/small-item-desktop \
  --config /etc/small-item-classifier/config.yaml --configured-camera
/opt/small-item-classifier/current/.venv/bin/small-item-diagnose \
  --config /etc/small-item-classifier/config.yaml --probe-camera
```

Run GUI in Xterm under xrdp/Openbox. Manual --camera 0 still works. Stop GUI
and diagnostics before starting the MCU runtime (exclusive camera ownership);
use the runtime snapshot viewer while the service operates. Native installer
does not start GPIO/MCU services automatically. Disable lighting in YAML
until SPI/LED wiring is verified. The UART runtime retains its existing
initialization, capture-failure teardown and retry logic and requires a frame
before protocol READY. No vendor camera binaries or legacy overlays needed.

## Remaining bench validation

- Cold boot/replug, sustained V4L2 stream, verify cable/power/port if unstable.
- Recalibrate hue, ROI, lighting and camera controls; verify RGB and frame
  shape under actual optics.
- Validate real MCU UART request/result, heartbeat, latency and freshness,
  and recovery after unplug/replug. OpenCV I/O can block and buffering is
  device-dependent; watchdog behavior must be tested on hardware.

# Live sorting monitor and editable runtime profiles

This is the primary interface for the appliance GUI. The sorting service
continues running without a graphical session, and **only it** owns the CSI/USB
camera, UART, and WS2812 illumination. The GUI is a viewer and local operator
for that running service; it never needs a second camera session.

## Boot and launch

The graphical image creates a dedicated `classifier-ui` operator account.
LightDM automatically logs it into Openbox and opens `small-item-desktop`
against the existing service stream. The system's sorter starts independently
with systemd and does not wait for X11. The same Openbox autostart opens the
integrated monitor in RDP and VNC sessions (when enabled); no second preview
window is started. `--headless` builds do not start a graphical seat.

Launch manually from an Openbox terminal:

```sh
/opt/small-item-classifier/current/.venv/bin/small-item-desktop \
  --config /etc/small-item-classifier/config.yaml \
  --snapshot /run/small-item-classifier/remote-preview.jpg
```

Without an explicit source, `small-item-desktop` selects the operational
stream automatically when the service runtime directory exists. On a development
PC with no appliance runtime directory it retains manual camera/file controls.

## Video and sorting diagnostics

At boot, systemd configures:

| Path / setting | Purpose |
| --- | --- |
| `SIC_PREVIEW_FILE=/run/small-item-classifier/remote-preview.jpg` | Most recent atomic, RGB-correct camera frame |
| `SIC_PREVIEW_FPS=15` | Target publication cap; not a measured display framerate |
| `SIC_STATE_FILE=/run/small-item-classifier/operational-state.json` | Actual sorter readiness, profile identity, last class and score |
| `SIC_CONTROL_SOCKET=/run/small-item-classifier/control.sock` | Local-only profile command channel, Unix socket mode 0660 |

The service captures frames in its main event loop at up to the configured
preview rate, dropping all intervening frames rather than queueing old images.
It uses a JPEG in `/run` (RAM-backed on the appliance), and the GUI checks
modification timestamps and only decodes/renders frames after an update. The
GUI shows frame age for an individual published image, and clears stale frames
after three seconds. Sorting responses retain priority as far as one
single-thread event loop allows; JPEG encoding and camera capture still consume
Pi CPU and should be benchmarked under load.

The GUI displays the **service's** last actual result, not an independent
continuous inference. Diagnostic scores are heuristic for HSV and must not be
treated as calibrated probabilities. The live view does not freeze when a
result arrives; detected bounds refer to the classification capture, and are
not overlaid onto a potentially different live frame. The separate local
inference checkbox is an opt-in test workload, and is normally off.

## Profile workflow

1. Open **Profiles / live apply**. The UI imports the current active robot
   profile at startup, unless unsaved edits are already present.
2. Import a JSON profile, or edit detection, crop, classes, bins, and lighting
   using the existing editors. Changes stay in an in-memory draft until applied.
3. Use **Update draft from edited settings** to validate the field values, then
   **Apply draft to running robot** to request an atomic classifier swap.
   The service builds a new backend before replacing the active one; it
   reports a rejection without updating the active profile if validation fails.
4. Use **Export draft profile** to save a reusable JSON artifact. Export does
   **not** apply or persist it to the appliance startup config.
5. **Reload active robot profile** discards the draft after confirmation.

The exported `sic-profile-v1` document wraps the full machine configuration:

```json
{
  "format": "sic-profile-v1",
  "name": "My sorting setup",
  "config": {
    "camera": {},
    "serial": {},
    "roi": null,
    "classifier": {},
    "lighting": {}
  },
  "color_sort": null
}
```

The `config` object must contain valid, complete settings rather than the
empty placeholders shown above. Existing version-1 JSON color sorting
profiles remain importable. A color profile's routes and bin IDs remain logical:
the ESP32 must independently implement/validate its physical routes.

**Hot swap constraints:** the camera and serial settings must match those of
the running service. Reconfiguration of hardware, including resolution, requires
a controlled service restart. In single-byte UART mode, changing class IDs or
labels is rejected until the MCU mapping has been coordinated. The active
profile lives in RAM only: a restart returns to the startup config/profile.
For production deployment, persist the validated file and restart at a
safe/idle point under the normal configuration management process.

The local socket is accessible only to the `classifier` group and processes
with sufficient local privileges. The graphical operator account is in that
group but not in the camera, SPI, or UART hardware groups. It is **not** a
remote network API or an authentication boundary against local privileged users.

## Acceptance testing on a real Pi 4

Measure and record for camera idle/continuous sorting: capture-to-JPEG age,
GUI frame cadence, RDP/VNC encode time, CPU usage, camera/CSI failures,
heartbeat jitter, UART response p95/p99 latency, and illumination settling.
Verify that profile validation failure leaves the old classifier operational;
that service restart reverts volatile edits; that unplugging the camera clears
stale frames; and that changing class maps cannot cause wrong-bin actuation.
The 15 fps target is a configured cap, **not a verified end-to-end latency
guarantee**. If it causes UART jitter on hardware, lower
`SIC_PREVIEW_FPS` in a systemd override and remeasure.

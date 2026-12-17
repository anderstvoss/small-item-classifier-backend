# Service-owned operator GUI

The default Pi desktop opens `small-item-operator`. It is **not** a camera
client: the headless classifier systemd service owns camera, UART and SPI.
The GUI reads the newest JPEG published by that service and sends local
commands through `/run/small-item-classifier/control.sock`.

## Interface

- **Global execution mode**: automated (inference on every ESP32 request) or
  injectable (the MCU's next classification request waits for an operator).
  A pending request must be resolved before leaving injectable mode.
- **Left column**: full-frame video, a drawn inference crop in automated
  and developer modes, or an optional object **annotation box** in injectable
  mode. Localized HSV searches only the configured crop (or the full frame
  when no region is configured), and calculates hue from the selected object.
  Classical and neural models use the same configured crop for inference.
  Imported HSV profiles may define an explicit detection region; drawing a
  rectangle replaces that region while retaining the imported bin mapping.
  LED HSV and brightness take effect via `set_lighting` without opening a
  second SPI driver.
- **Right column in automated mode**: method selector, ordered hue rules
  (first acceptable row wins), or model training and deployment. Class 0
  is reserved for reject/unknown.
- **Right column in injectable mode**: dataset annotation on/off and
  service-writable dataset path. Preloaded ASCII class digits are listed
  below the camera, with FIFO or LIFO selection; `0` means reject. Press Enter or Add to queue the current entry; the text stays selected for repeating Enter or typing a replacement.

All device control occurs on the service side. Moving the crop or editing
classes only changes an in-memory profile until **Apply Profile** succeeds.
Profiles can be loaded or saved as JSON or TOML. The toolbar distinguishes **APPLIED**, **NOT APPLIED**, and **ACTIVE PROFILE UNVERIFIED**. Apply commits edits to the selected hue rule and checks the returned active profile through a separate runtime readback. Rejected or mismatched applies retain the draft and display an error. **Reload Active Profile** reads the running service, not the boot configuration on disk. Changes to class IDs or labels in byte mode require explicit confirmation of physical bin assignments; no firmware or wire protocol changes are made.
**Apply Profile** is not persistent across reboot; save the profile separately.
Existing ordered-priority HSV profiles with a non-null ROI now enforce that
ROI; set it to null and omit any explicit region to retain full-frame search.
HSV component area and expected-center checks are relative to the search
region, so a very tight crop may require adjusting the area thresholds.

## UART behavior

When injection is selected, the service intercepts the normal `C` (byte)
or `classify` (JSON) message. If **Always send class** is checked, the fixed class takes precedence over the queue (including class 0); uncheck to resume the preserved queue. Enter or Apply commits a changed fixed-class field. Enabling it also answers an already pending request. Leaving Injectable disables the override. No bytes are sent without a pending or incoming request. If a queued class exists, it responds
immediately. Otherwise it holds one captured frame and one pending request,
and publishes the exact pending frame to
`/run/small-item-classifier/injection-preview.jpg`. When a response is
entered, the service sends it on UART. Concurrent requests are refused with
`E` (byte mode) or `injection_busy` (JSON mode).

An unanswered request returns class **0 after 2 seconds** by default, to
stay below the existing 3-second MCU response timeout. For interactive use,
first flash firmware with a 60-second classification timeout (the updated
byte-UART demo retains its 3-second ping timeout), then set
`SIC_INJECTION_TIMEOUT_S=55` in a systemd service drop-in and restart the
service while idle. Coordinate JSON/production MCU timeout independently;
leave margin for capture, LED settling, and UART scheduling. The setting
accepts finite positive values up to 55 seconds.
A queued entry also consumes a full-resolution camera frame, independent
of the live monitor's capture. Mode and queue state are volatile (not saved
to profile or rebooted). Automated operation is the boot default.

## Dataset capture

### Manual raw acquisition

In Injectable mode, choose the output folder in **Raw image capture** and press
**Capture and Save Image**. The service saves one full-resolution, uncropped
PNG in that folder (default `/var/lib/small-item-classifier/datasets/continuous`).
If an ESP32 classification request is pending, the saved image is that exact
request frame; otherwise the service captures a fresh frame. Neither operation
sends a class, consumes a queued class or changes the fixed-class setting.
The GUI reports the saved path only after the background disk writer succeeds,
or displays a failure. Images are unlabeled and do not enter verified training
data automatically. Continuous acquisition need not be enabled.

### Continuous raw acquisition (0.2.0)

In Injectable, choose an output folder under `/var/lib/small-item-classifier/datasets`, set the interval (default 1 s, range 0.2–3600 s), and check **Capture continuously**. Uncheck to stop or leave Injectable. **Apply capture settings** updates an active capture. The service writes unique full-resolution RGB PNGs directly into that folder, including while no ESP32 request is pending. These are unlabeled acquisitions, not verified training samples; label them later before training. The GUI reports cumulative per-service saved, dropped and failed counts. A bounded background writer drops frames on overload rather than waiting on disk in the UART loop. Previously accepted writes may finish after stopping. Capture settings are volatile and the requested interval is best effort, not a hard real-time frame rate.

### Request-associated annotation

Enabled collection requires a writable directory under
`/var/lib/small-item-classifier/datasets`; the systemd service is
restricted to that tree and `/run`. This is intentional rather than
granting access to arbitrary operator home directories.

Each injection stores the **original full-resolution RGB frame** as PNG.
An explicitly confirmed nonzero class and a physical object ID are required
for a verified record in `samples.jsonl`. Reuse that ID for repeated frames of
the same physical item. Bounding boxes are optional; class-only records have
null boxes and are included in classification training but omitted from COCO
detection exports. Queued or fixed responses, unknown class 0 and captures without a
valid physical object ID remain under `pending/` with
`operator_verified=false` and are excluded from training. Request-associated image writes also use the bounded background writer; failures or dropped writes are reported without changing the serial response.

Use the existing training pipeline with a crop selected in the GUI:

```sh
small-item-train /var/lib/small-item-classifier/datasets/injection \
  --output ~/models/latest --engine forest --cv-folds 3 \
  --crop 120,80,400,320
```

`--crop` is applied **only during training**. Stored images and annotation
boxes remain full-frame. The trained profile in the output directory
identifies the crop; changing a model crop invalidates deployment until
retraining. `random_forest` is called `forest` in the training CLI;
`logistic`, `cnn`, and `mobilenet` are also available.
Neural-model training may need the optional heavyweight dependencies and is
usually better run on a workstation. Cross-validation is at least three
folds. The existing export includes COCO annotation and neutral VLM
fine-tuning records for annotated samples.

## Sorting methods: localized object detection

The Sorting method menu offers three HSV options:

- `localized_hsv_legacy`: original detect-first method. Threshold saturation and
  value, apply morphology, find connected components, select a dominant eligible
  object, then classify its circular mean hue against the nearest hue center.
  A sufficiently dominant object can be accepted even when smaller eligible
  components are present; comparable components are rejected.
- `localized_hsv`: detect-first method with strict single-component rejection
  and first-match hue rules.
- `auto_object_hsv`: per-hue connected-component detection and ordered rules;
  requires an explicit rectangular crop and exactly one qualifying component
  in the union of all qualifying pixels.

The legacy menu selection is stored as `backend: localized_hsv` with
`ordered_priority: false`. Existing profiles retain their behavior; no new
wire protocol or backend identifier is required. Select Object detection settings
for the localized methods to stage shared saturation/value thresholds, connected
pixel area, morphology, center bias and the legacy dominance ratio. Stage the
settings, then Apply Profile. Per-class settings remain separately editable.

Developer mode displays a green detected-object bounding box only on the exact
published preview frame that produced the inference result. Developer preview
updates at the classification cadence (up to five per second); automated camera
preview and UART behavior are unchanged. Production gallery retains its existing
historical bounding-box overlay.

## Launch and build

```sh
small-item-operator --config /etc/small-item-classifier/config.yaml \
  --snapshot /run/small-item-classifier/remote-preview.jpg
```

The image always launches the operator GUI on local Openbox autologin.
The older `small-item-desktop` binary remains available for explicit standalone
diagnostics; there is no legacy GUI image-build option. Existing `start-classifier-*.sh` launchers
point to the service-connected interface in new images; separately
opening camera hardware from the desktop is not supported by the operator
GUI.

The service emits latest-frame JPEG snapshots, not an RTSP transport.
Intermediate frames are dropped rather than queued. The default publisher
is 30 FPS and the GUI polls at 20–30 FPS; latency depends on JPEG encode,
camera and CPU load. Control requests are serialized with camera work.
Measure actual latency on the Pi before relying on deterministic timing.

## Known commissioning checks

1. Verify the service starts and the operator sees a fresh picture, including
   while idle (no ESP32 requests).
2. Test P/C byte UART, JSON classify, timeout=0 and queue order with **motors
   disconnected**. Set a compatible ESP32 classification timeout before increasing the Pi timeout.
3. Check HSV control while the service is running and LED changes without
   SPI contention.
4. Draw a box on the raw frame, save annotated injection, then train
   using a **different crop** to confirm the uncropped-source workflow.
5. Save/load TOML and JSON, apply a changed profile, and verify the operator
   GUI launches from the desktop menu. A changed class map in byte UART requires matching ESP32
   firmware and is intentionally blocked during live hot swap.

## LED commissioning and recovery (Nov 23 triage)

Two independent `small-item-led-test` runs successfully cycled red, green,
blue, white and off at intensity 16/255. This demonstrates the **physical
SPI/GRB/WS2812B path** can function; it does not validate the installed
operator GUI. Earlier release-457 and direct-installed-patch testing found
the old GUI sometimes sent values from the applied profile rather than
from its lighting editor, profile applies could turn off the ring, and
the service control socket/state could be missing despite a running camera
service. The new UI sends the actual HSV-derived RGB through the service,
shows a last-acknowledged LED state distinct from the staged profile,
and identifies a GUI/service package version mismatch.

- The Pi service is the **only SPI owner** in normal operation. The GUI
  never opens `/dev/spidev0.0`. A new HSV command is acknowledged only
  after the service driver call succeeds. The ring driver caches unchanged
  values to reduce traffic; **Resend selected color** transmits again even
  for unchanged RGB to recover after a ring power cycle.
- Sliders coalesce rapid updates on a worker thread; a delayed socket
  command must not freeze camera preview. Optical `settle_ms` remains
  configured (normally 250ms), and an ESP32 classification waits for
  the illumination settle time before capturing a new frame.
- A service-side LED status snapshot shows enabled, configured RGB,
  SPI ownership, last successful transfer, and an estimated LED-current
  upper bound. It cannot measure the LEDs' actual output or VDD.
- Applying a loaded profile with lighting **disabled** while LEDs are
  running requires an explicit UI confirmation. Profiles keep HSV
  controls as editor metadata plus their actual RGB output.
- Previously, powering the entire ring from the Pi caused an undervoltage
  flag, which went away after a USB-C cable replacement in a 90-second
  CPU plus white-LED stress check. This is an electrical constraint, not
  a software bug. Full white is a worst-case ~720mA LED load. Check
  the 5V power path; the independently confirmed brightness-16 test
  is an appropriate first commissioning step. Any future supply
  increase must be measured against the actual LED rating.

### Verify the running software (not only installed files)

```sh
R=$(readlink -f /opt/small-item-classifier/current)
echo "release: $R"
"$R/.venv/bin/python" - <<'PY'
import small_item_classifier.operator_gui as ui
import small_item_classifier.runtime as runtime
print("operator:", ui.__file__)
print("service:", runtime.__file__)
PY
systemctl status small-item-classifier.service --no-pager
ls -la /run/small-item-classifier/
cat /run/small-item-classifier/operational-state.json
```

The `package_dir` in the operational state should match the running
GUI's package path. An old already-running xrdp/Openbox GUI process
must be restarted after deployment; rebuilding/repointing `current`
alone cannot update an already-running process.

### Independent SPI test, motors safely disabled

```sh
sudo systemctl stop small-item-classifier.service
sudo -u classifier /opt/small-item-classifier/current/.venv/bin/small-item-led-test \
  --cycles 1 --brightness 16
sudo systemctl start small-item-classifier.service
vcgencmd get_throttled
vcgencmd measure_clock core
```

Never run the independent LED test concurrently with the classifier.
A locked SPI device indicates another owner. This test should show
red, green, blue, white, and then black. If it passes but operator
controls fail, investigate the **service control path** and active
release rather than changing GPIO wiring.

The Pi 4 image pins `core_freq=500` and `core_freq_min=500` to stabilize
SPI-emulated WS2812 timing. The driver uses SPI0 MOSI / GPIO10 /
physical pin 19, GRB byte order at 2.4 MHz, and a 12-pixel ring.
Software does not provide a fail-safe power disconnect for latched
WS2812 LEDs.

### Older Pi images updated in place (SSH deployment)

The offline SSH updater now recognizes the operator GUI in a new release.
If the existing `small-item-classifier.service` lacks the state socket and
control environment, the updater installs a **restricted systemd drop-in**
under `/etc/systemd/system/small-item-classifier.service.d/`, provisions
the classifier-owned dataset directory, and reloads systemd **before**
the idle-approved service restart. This fixes the earlier discrepancy where
the LED CLI worked but the deployed service had no operational control
socket/state. It refuses unfamiliar service executables and customized
operator drop-ins instead of overwriting them.

After service health verification, the updater also migrates only the
known image-managed Openbox autostart line to launch the operator GUI.
The shell launcher always selects the operator GUI; an older release without
that entry point must be launched manually if explicitly required. Unrecognized/custom autostarts are left untouched.

This migration is in the **new deployment scripts**. Using the old
already-installed `/usr/local/sbin/classifier-update` may not apply
the migration; the offline SSH deployment transfers its own pinned
installer/updater. An already-open xrdp window still uses its old
GUI process until that session is restarted.

```sh
systemctl cat small-item-classifier.service
ls -l /run/small-item-classifier/control.sock
cat /run/small-item-classifier/operational-state.json
```


## Production mode (0.2.0)

Select **Automated** execution and click **Production mode**. This is a read-only
operator display; entering, switching views, and exiting do not change execution,
send UART commands, or apply staged settings. If the service switches to another
execution mode, the GUI exits production automatically.

- **Live**: full-frame camera with the applied inference bounds (rectangle
  enclosing a nonrectangular HSV region), active profile name, recent
  classification response table, and service status.
- **Gallery**: newest-first scrolling grid of thumbnails taken from the same
  full camera frames used for actual UART sort responses. Display 6, 12, 18 or
  24 (default 12). Each tile includes timestamp, class, source, profile and
  inference/response times.
- **Inference time** is backend-reported classification latency; injected
  decisions show no inference time. **Response time** is measured from
  beginning request processing through the UART write, including lighting,
  capture, classification or manual wait, but not MCU actuation or UART
  delivery confirmation. A returned class is not proof of a physical sort.
- History includes automated and injected UART responses, not developer
  previews, pings or errors. Metadata is retained for the last 24 responses
  even if a thumbnail is dropped; a bounded asynchronous worker saves resized
  JPEG thumbnails under the service runtime directory, not the training dataset.
  History is volatile and resets on service restart. Crop overlay uses actual
  backend inference bounds, including full-frame fallback where applicable.

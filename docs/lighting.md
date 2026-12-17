# 12-pixel WS2812B camera illumination

The Raspberry Pi 4 drives all **12** WS2812B pixels, arranged around
the camera, with one RGB value per sorting profile. All pixels show the
same color. The configured illumination is applied **before** Picamera2
opens and held steady throughout capture/classification. The program
reasserts the configured RGB every 500 ms in the service loop and before
sorting captures (including injectable captures). It turns
the ring off during a normal shutdown or camera-fault teardown.

**Hardware caveat:** WS2812B pixels latch their last setting. If the Pi
loses power or crashes, software cannot guarantee the ring goes dark.
A separately switched LED power rail is needed for fail-safe physical off.

## Automatic recovery

The service forces retransmission of the committed RGB without requiring a GUI
connection or changing the profile revision. Healthy periodic transfers do not
restart optical settling. Two consecutive detectable SPI refresh failures
release the device; a subsequent attempt reopens it and reasserts RGB.
Recovery from a detected failure restarts the configured settling interval.
The operational LED status reports refresh_count, refresh_failures,
consecutive_refresh_failures, recovery_count and last_spi_at.

SPI has no LED readback: a silent ring power loss can be corrected by the next
successful transmission but cannot be counted as a detected recovery. A
pre-capture transmission cannot guarantee camera exposure has settled following
an unobserved power loss. The 500 ms interval is best effort in the synchronous
runtime loop; blocking camera or UART operations can delay it.

For physical validation, with the appliance safely idle, interrupt the LED
supply using a suitable switch (keep common ground connected and prevent
backfeeding the unpowered ring through DIN). Restore power and verify the
original color returns without GUI interaction. Repeat with the GUI closed;
verify disabled lighting remains disabled. Check journalctl for detectable SPI
errors and recovery events. Do not intentionally short the supply.

## Optional optical illumination guard (experimental)

Disabled unless the machine camera configuration includes an explicit
illumination_guard mapping. Example only (not calibrated for any appliance):

```yaml
camera:
  illumination_guard:
    roi: [10, 10, 20, 20]
    min_luma: 60
    max_luma: 140
    calibrated_rgb: [100, 100, 100]
```

Use a fixed reference target outside the sorting path. Lock exposure, gain,
and white balance (V4L2 controls for USB cameras), and measure the reference
ROI with the ring healthy and off under representative ambient lighting.
Set bounds that distinguish those conditions; do not use the example values
without measuring. Recalibrate after changing lighting RGB or camera settings.
The guard blocks sorting when the active LED color does not match the
calibrated RGB. Remove the mapping and restart to disable the guard. Full
profiles must preserve the machine camera configuration for hot-swap.

The service measures the mean RGB-derived luma of the actual sorting frame.
If outside limits it retransmits LED data, waits for the configured settling
delay, and captures once more. Persistent failure returns an error, not a
sorting class. Replay is unaffected. Developer preview and continuous
dataset capture are not guarded. The guard cannot prove all LEDs are lit;
ambient light, automatic exposure, occlusion and camera buffering can defeat
or delay detection. Verify timing and fault behavior on the actual MCU and Pi
before enabling in production.

## Raspberry Pi 4 wiring

| Signal | Connection |
| --- | --- |
| Data (Pi output) | **BCM GPIO10**, header **pin 19** (SPI0 MOSI) |
| Data (ring input) | Pi GPIO10 -> 74AHCT125 level shifter -> 330-470 ohm series resistor -> ring **DIN** |
| Level shifter VCC | Regulated **5 V**, output enable asserted |
| LED +5V | Regulated 5 V supply with enough current |
| Ground | LED power GND, Pi GND (header pin 6), and shifter GND all common |
| Other SPI0 pins | SCLK, MISO and CE0 are **not wired** to the ring |

At maximum white intensity, use the conservative design envelope
**12 x 60 mA = 0.72 A** for conventional WS2812B pixels, plus margin.
A separate regulated 5 V supply rated at least 1 A is practical; do not
exceed the Pi's own 5 V supply budget if powering from its rail.
Add a 470-1000 uF electrolytic capacitor close to the ring across +5V/GND
(correct polarity) and connect ground before data. Short wires help reliability.

WS2812B VIH may be 0.7 x VDD, so the Pi's 3.3 V logic-high cannot be
assumed valid with the LEDs at 5 V. Use a **5 V-powered AHCT** level shifter
(74AHCT125, for example), not an I2C open-drain translator. Never connect
a 5 V signal directly to a Pi GPIO.

This driver encodes each WS2812B data bit using three SPI bits at 2.4 MHz:
0 -> 100 and 1 -> 110, in WS2812B **GRB** on-wire order. Each
12-pixel update is one transfer bracketed by 320 us of low bits.
There is no GPIO18 PWM/DMA requirement and no root-only driver.

References: [Pi SPI0 pinout and enablement](https://github.com/raspberrypi/documentation/blob/master/documentation/asciidoc/computers/raspberry-pi/spi-bus-on-raspberry-pi.adoc);
[WS2812B timing and input-voltage datasheet](https://www.mouser.com/datasheet/2/321/28085-WS2812B-RGB-LED-Datasheet-709236.pdf).

## Physical commissioning (Pi 4)
 
A deployed image booted and supported direct Ethernet, xrdp/Openbox and the
desktop GUI. SPI initially appeared root-only; a udev group rule restored
classifier access. The 12 RGB WS2812B LEDs flashed randomly until the Pi 4
core clock was fixed at 500 MHz (`core_freq=500`, `core_freq_min=500`).
The original 2.4 MHz GRB encoder then worked at measured LED VDD near 4.9 V.
This is a single hardware observation, not guaranteed 3.3 V logic compatibility
for every WS2812B revision; retain AHCT shifting in the production design.
Bidirectional UART with MCU-triggered classifications and simultaneous
operational GUI snapshots was subsequently confirmed on the existing image.
Long-term LED reliability and rebuilt-image validation remain outstanding.

```bash
sudo systemctl stop small-item-classifier
sudo -u classifier /opt/small-item-classifier/current/.venv/bin/small-item-led-test --cycles 1
# Optional local camera + manual LEDs, as a logged-in user in the spi group:
/opt/small-item-classifier/current/.venv/bin/small-item-desktop --config /etc/small-item-classifier/config.yaml --configured-camera --physical-lighting
```

The runtime, CLI and opt-in desktop use a cooperating exclusive SPI device
lock. Stop legacy runtimes and external raw SPI programs first; the lock is
advisory, and does not guarantee physical off after abrupt termination.
For an already deployed Pi use `scripts/install-pi-hardware.sh --ack-idle`
as root from the trusted checkout before the application updater. It installs
persistent udev rules (matching the primary UART DT alias), diagnostic APT
packages (`ip`, `v4l2-ctl`, `gpioinfo`, `pinctrl`, `vcgencmd`) and clock settings, preserving a boot-config backup. Use
`--skip-apt` only when the Pi is offline and install diagnostics later.
Reboot before testing. See [in-place updates](pi-in-place-updates.md).

## Image and deployment

The appliance image enables SPI0 with `dtparam=spi=on` in boot
configuration, installs `python3-spidev`, and grants the classifier
systemd user access through the `spi` group. On an existing Pi:

```bash
sudo raspi-config nonint do_spi 0
sudo apt-get install python3-spidev
sudo usermod -aG spi classifier  # if running as the classifier service account
ls -l /dev/spidev0.0
```

Reboot after changing SPI firmware settings; restart the service after
group membership changes. The built image's Python venv uses
`--system-site-packages` to import `spidev`. If SPI is unavailable
or permission is denied with lighting enabled, classifier startup sends
an `initialization_failed` diagnostic over UART and retries rather
than falsely asserting READY.

`configs/hardware.json` reserves BCM10. Do not connect other SPI0
MOSI peripherals to this bus when ring control is in use.

## RGB profile

The built Pi image uses `configs/sprinkles.yaml` with lighting enabled.
The default `load_config()` profile disables lighting to support tests
and computers that lack Pi hardware.

The appliance YAML config or the `lighting` section of the versioned
JSON color-sort/bin profile can contain the following keys:

```json
{
  "lighting": {
    "enabled": true,
    "rgb": [2, 2, 2],
    "pixel_count": 12,
    "settle_ms": 250,
    "editor": {
      "hue_deg": 0.0,
      "saturation_pct": 0.0,
      "value_pct": 10.74,
      "brightness_pct": 7.21
    }
  }
}
```

- `rgb`: RGB integer values **0-255**, red first. Example:
  `[255,0,0]` is red; `[0,0,255]` blue; `[0,0,0]` off.
- `pixel_count`: fixed **12** for this optical hardware.
- `settle_ms`: delay after setting lighting, before opening the
  camera; does not guarantee that automatic exposure/white balance
  have converged. Lock optical settings for repeatable color bins.
- **Default operator GUI (new image builds)**: service-owned live LED
  controls below the camera expose Hue, Saturation, Value, Brightness,
  Enabled and **Resend last color**. The GUI transmits the displayed HSV
  controls as actual RGB over the local operational socket; it never
  opens SPI or takes ownership of the camera. Successful commands update
  the in-memory profile lighting and are separately saved when a profile
  is exported. An acknowledg-ment means the service's SPI transfer
  succeeded, **not** that emitted light was optically measured.
  Profile apply confirms before switching an enabled ring off.
  The profile's settling delay is preserved during live adjustments.
- **Legacy diagnostic GUI**: the PR15 profile editor displays RGB color
  and profile lighting; its opt-in physical SPI tool requires the
  classifier service to be stopped first. The legacy launcher is no
  longer the normal production control path.

Changing illumination color changes the observed object color.
Recalibrate hue references and validate the camera exposure/white
balance whenever lighting changes. Physical electrical and optical
testing is required: automated tests cover encoding and startup order,
not actual LED behavior.

## Profile precedence and legacy compatibility

With `small-item-classifier --config configs/sprinkles.yaml --profile sort.json`,
the JSON sorting profile's `lighting` mapping overrides the YAML lighting
settings. Older version-1 sorting profiles without this mapping still
load and inherit the YAML setting (or generic defaults if no config).
The setup dialog fills in inherited lighting when editing a legacy profile,
so a subsequent JSON save includes the new field. The MCU
`routing_map_id` deliberately does not change if only lighting changes.

The `--config` option is for a machine configuration; pass versioned
sort/bin JSON files through `--profile` to preserve routing.

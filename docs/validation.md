# Validation checklist

Unit tests do not establish real hardware readiness. This file lists the
manual verification required to turn the draft PR into an approved appliance.

## Development tests

```bash
python -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
pytest -q
python -m compileall -q src training
python benchmarks/bench_hsv.py
python -m small_item_classifier --image tests/images/example.jpg --once
```

The last command requires a user-supplied sample image. The default ROI is
[200,120,240,240] for a 640x480 frame, so supply an appropriately sized image
or a local configuration with `roi: null`.

## Pi4 / image gates

- Build using `image/build.sh` on a supported native ARM64 Debian host.
- Compare compressed image sha256, flash, boot and verify login provisioning.
- Use `systemctl status small-item-boot-ok small-item-classifier` and
  `journalctl -u small-item-classifier -b --no-pager`.
- Confirm `/dev/spidev0.0` exists, unprivileged service user is in `spi`,
  SPI0 MOSI GPIO10 passes through a 5 V logic shifter, and the 12-pixel
  ring responds correctly to `[255,0,0]`, `[0,255,0]`, `[0,0,255]` and
  `[0,0,0]` profiles. Inspect output with logic analyzer if possible.
- Measure LED supply voltage/current and voltage on DIN at full white.
  Verify 5 V supply margin, common grounds, data resistor and bulk capacitor.
- Compare images under configured RGB illumination, lock exposure and white
  balance as appropriate, and validate classifications across restart and
  under changed illumination. Confirm LEDs extinguish on software teardown;
  test physical power interlock separately for loss-of-Pi-power.
- Check `rpicam-hello --list-cameras`, `/dev/serial0`,
  camera color order using red and blue objects, and non-root capture permissions.
- Verify GPIO23 logic level before, during and after boot and shutdown.
- Check UART RX/TX at 3.3 V with common ground; issue HELLO and CLASSIFY;
  verify sequence IDs and heartbeat timeout behavior.
- Confirm real EEPROM `WAKE_ON_GPIO=1`, GPIO17 shutdown, GPIO3 wake.
- Power-cycle while motors are inhibited; test dropped UART messages and
  classifier process crash. Reset/reboot must never cause stale actuation.
- Measure capture-to-response p50/p95/p99 separately from image-processing
  time. Validate thresholds using independent object batches and lighting.
- Confirm login-free headless boot, direct-console `startx` from a provisioned
  user, SSH key authentication, and no exposed passwords.

## Limitations known before hardware testing

- The HSV algorithm expects one colorful isolated object over a contrasting
  low-saturation background. White/black/brown objects and merged sprinkles
  need additional segmentation/features or trained classifiers.
- Camera exposure/white balance are not yet locked after calibration; on-device
  optical setup needs a calibration pass.
- A triggered request currently samples a camera frame on demand. Sub-frame
  synchronization and hardware strobe handling are not implemented.
- ML models can exceed MCU deadlines. Remote VLM calls are not real-time safe.
- Full image-builder execution, GPIO behavior and PiCamera2 have not been
  exercised in CI; this is a build recipe requiring on-device verification.

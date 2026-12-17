# Small Item Classifier Backend

Vision and control software for **Sprinkle-Separator-Inator**, a small-item color sorting appliance built for UC Berkeley ME 102B.

The Raspberry Pi handles camera acquisition, classification, profiles, training and operator interfaces. An external ESP32 controls the sorting mechanism and requests classifications over UART. The repository contains reusable classifier software and commissioning examples, not the machine-specific control firmware.

## Quick start

Desktop (Python 3.11+; install Tk for GUI support on Linux):

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[desktop,dev]'
small-item-desktop --camera 0
python -m pytest -q
```

Raspberry Pi 4 (64-bit Raspberry Pi OS Trixie, USB camera): follow the [native installation guide](docs/native-pi-install.md). An optional [local image build recipe](image/README.md) is included; no prebuilt OS images are distributed.

## Capabilities

- HSV segmentation, object detection and trained classical/neural classifiers; profile-based ROI, lighting and bin routing.
- Automated and manual-injection sorting, operator production monitoring, calibration, dataset collection and model training.
- Native Android operator via direct USB (ADB reverse) or isolated Ethernet; desktop and Android simulators.
- Default single-byte UART protocol (`P` → `K/E`, `C` → `0–9/E`); MCU commissioning examples and optional legacy JSON protocol.

## Documentation

- [Documentation index](docs/README.md)
- [Operator GUI](docs/operator-gui.md) · [Android operator](docs/android-operator.md) · [Profiles and training](docs/guided-model-training.md)
- [UART and commissioning](docs/byte-uart.md) · [Hardware configuration](docs/generated-wiring.md) · [Offline deployment](docs/offline-ssh-deploy.md)

This is experimental coursework software for a supervised, isolated appliance; validate each hardware integration independently. See [security assumptions](SECURITY.md).

## License and disclosure

[MIT](LICENSE). Third-party components retain their respective licenses; see [third-party notes](THIRD_PARTY.md).

**AI agent usage:** AI coding agents assisted with software development, testing, and documentation.

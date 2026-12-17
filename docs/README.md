# Documentation

## Setup and operation
- [Native Raspberry Pi installation](native-pi-install.md) and [local image recipe](../image/README.md)
- [Standalone desktop test bench](desktop-testing.md), [service-owned operator GUI](operator-gui.md), [production monitoring](live-monitor.md)
- [Android operator](android-operator.md), [USB/Ethernet transport](android-transports.md), [development API](android-dev-api.md), [serial logs](android-serial-logs.md), [Android simulator](android-simulator.md)
- [VM simulator](vm-simulator.md) and [offline SSH deployment](offline-ssh-deploy.md)
- [Application updater](pi-in-place-updates.md), [remote access](remote-access.md)

## Classification and calibration
- [Color sorting profiles](color-sort-profiles.md), [lighting](lighting.md), [auto-object HSV](auto-object-hsv.md), [localized hue sorting](hue-sorter.md)
- [Guided training](guided-model-training.md), [experimental classifiers](experimental-classifiers.md), [capture replay](capture-replay.md), [model deployment](model-deployment.md), [offline calibration](offline-calibration.md)

## Hardware interface
- [Single-byte UART](byte-uart.md) (default), [legacy JSON protocol](protocol.md), [MCU reference code](../mcu/README.md)
- [Generated wiring](generated-wiring.md), [MCU power control](mcu-power-control.md), [commissioning](commissioning.md), [fault diagnostics](fault-diagnostics.md), [validation plan](validation.md)

## Scope

Dated audit, camera and commissioning records describe historical development
observations, not acceptance evidence for this release. The current source is
provided without machine-specific control firmware, raw datasets, built
binaries or historical release artifacts. Refer to the hardware interface
guides when integrating your own MCU control code.

See [source release readiness](release-readiness.md) for the publication scope
and validation limitations.

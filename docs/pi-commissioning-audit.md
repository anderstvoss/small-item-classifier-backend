# Physical Pi 4 commissioning audit

Operator-reported audit, 2026-11-18 local time. Deployed image built from
PR 28 branch aaf8031, Debian Trixie 13.7, kernel 6.18.60+rpt-rpi-v8,
active application image-seed. The repository changes in PR 29 are not
yet installed on the device.

## Confirmed on existing image

- Pi boots; direct Ethernet, xrdp/Openbox and desktop GUI work.
- USB webcam enumerates and captures; stable by-id index0 matches machine YAML.
- SPI0 MOSI BCM10 and PL011 UART0 TX/RX BCM14/15 are correctly muxed.
- UART serial0 DT alias /soc/serial@7e201000 matches ttyAMA0 OF node;
  UART device owner root:dialout mode 0660. Bidirectional UART, ready
  heartbeats and MCU-triggered results (including UNKNOWN rejects) observed.
- SPI device owner root:spi mode 0660 after temporary udev rule; 12 RGB
  WS2812B pixels operate with original 2.4 MHz GRB driver after setting
  core_freq=500 and core_freq_min=500. Measured core clock 500000992 Hz.
  Bench VDD near 4.9 V; direct 3.3 V signal is not guaranteed across variants.
- Operational GUI reads service preview snapshots while MCU classifications
  continue. No second camera handle is required.
- GPIO17 input pull-up; GPIO23 output high. GPIO character devices root-only;
  BOOT_OK service runs as root. Do not broaden GPIO permissions without need.
- No failed systemd units at audit time. Classifier intentionally stopped;
  its volatile runtime directory was absent as expected.

## Reproducibility gaps

Missing iproute2, v4l-utils, gpiod. raspi-utils-core and python3-spidev
already installed. raspberrypi-sys-mods absent; use only targeted rules,
not unrelated OS changes. Manual UART and SPI rules superseded by the
combined image rule. The DT-aware alias matches the observed hardware.
Keep upstream model-specific UART defaults; consolidate only project-owned
settings rather than removing upstream conditional sections or overlays.
Preserve persistent configuration, user launchers and boot backup.

The updater health marker helper was defined but not called with true at
successful initialization. Fix and test creation after UART/camera setup
and removal on teardown. This is a source finding, not an observed failed
update: no new application release was installed when audited.

## Power observation

Firmware reported throttled=0x50000 (historical undervoltage and throttling;
no current low-bit flags at sample time). Investigate the supply and cable,
especially under combined Pi, camera, LED and motor load. Do not turn this
into a software workaround or claim it was the cause of earlier LED behavior.
Recheck after a clean power cycle under representative load.

Final pre-shutdown audit: 15 undervoltage events in the filtered kernel log
(03:45–04:07 UTC) and three USB disconnects (03:51–03:52 UTC).
Their proximity does not establish that undervoltage caused the USB events;
manual replugging is also possible. Temperature was 49.6 C with no current
throttling flags. Investigate power delivery before combined-load testing.

## Storage and shutdown baseline

- SD card 119.3 GiB; boot FAT partition 256 MiB (51 MiB used, 20%);
  root ext4 partition 6 GiB (5.9 GiB filesystem, 1.8 GiB used,
  3.8 GiB available, 33%). Approximately 113 GiB lies outside the two
  partitions. Consider an optional supervised or first-boot expansion after
  validating the partition layout; expansion is not implemented by this PR.
- No matching MMC I/O or ext4 error messages in the filtered log; this is
  not a full storage integrity test.
- BOOT_OK service active; classifier, xrdp and BOOT_OK services enabled.
  Preserve the SD card as a recovery baseline until the candidate image
  and in-place deployment are validated.

## Remaining acceptance

Rebuilt image boot, migration and application update, GUI physical lighting,
VNC compatibility, full sorting/actuator safety and sustained power stability.
No secrets, full machine configuration, serial payload identifiers, user files
or credentials collected into this record. No automatic removal of unknown
local modifications.

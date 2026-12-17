# ESP32 USB serial log monitor

The ESP32's USB console is an **additional diagnostic connection**, not a
replacement for the GPIO14/15 UART classification protocol. Plug a data-capable
USB cable from the Pi USB-A host to the ESP32 Feather USB port. The Android
phone continues to connect independently by Ethernet or USB ADB reverse.

The gateway reads newline-terminated serial prints only; it never transmits
serial bytes or exposes an API for writes. The reader uses 8N1, no flow control,
and attempts to keep DTR/RTS deasserted. USB bridge drivers can still pulse
those lines on open, potentially resetting the MCU. Validate with motors
disconnected before enabling this feature, and keep the ESP32's existing power
arrangement and USB back-power limits in mind.

## Enable on an existing Pi

1. Deploy the application using the normal SSH updater with the mechanism idle.
2. Connect the ESP32 and identify its USB console:

       ls -l /dev/serial/by-id/ /dev/ttyUSB* /dev/ttyACM*

   Prefer the ESP32's exact by-id link (if available). Never choose the
   classification UART, and do not run a second serial monitor on that port.
3. Edit the existing root-owned gateway environment file; preserve its token
   and other settings:

       sudoedit /etc/small-item-classifier/android-gateway.env

   Add, substituting the actual device and firmware Serial.begin baud rate:

       SIC_SERIAL_LOG_PORT=/dev/serial/by-id/YOUR_ESP32_DEVICE
       SIC_SERIAL_LOG_BAUD=115200

   The port defaults to empty (disabled). Baud defaults to 115200. A direct
   /dev/ttyUSB0 or /dev/ttyACM0 path also works, but can change on replug.
4. The existing gateway has PrivateDevices=yes. Install an opt-in systemd
   drop-in with the ESP32 plugged in so its driver is registered:

       sudo systemctl edit sic-android-gateway

   Enter:

       [Service]
       PrivateDevices=no
       DevicePolicy=closed
       DeviceAllow=char-ttyUSB rw
       DeviceAllow=char-ttyACM rw
       SupplementaryGroups=dialout

   These rules permit USB serial tty groups, not the GPIO UART or general USB
   device nodes. The gateway process gains access to other USB serial devices
   in those groups; the reader itself opens only the configured path. pyserial
   needs a read/write descriptor to configure the tty even though the
   application never writes serial bytes. If the driver was not registered
   when the gateway started, plug the device in and restart the service.
5. Restart the gateway (not the classifier):

       sudo systemctl daemon-reload
       sudo systemctl restart sic-android-gateway
       sudo systemctl status sic-android-gateway

The optional reader retries every second on errors/unplug and clears the old
tail when disconnected or reconnected. No logs are written to disk. It keeps
up to 100 completed lines, at most 512 raw bytes per line; invalid UTF-8 is
replaced and oversized lines are marked truncated. Prints without a newline
are not yet displayed. If disabled, the rest of the gateway is unchanged.

## Android

Install the updated APK using the existing ADB workflow. A shared footer in
Showcase and Controls displays the newest print by default. Tap Logs to
select 1–100 recent prints; the setting is saved on the phone. The panel
scrolls for larger counts and lists newest first. Status and baud are shown
separately from the print count. The simulator returns explicitly marked
synthetic logs without opening any serial hardware.

The authenticated GET /v1/serial-logs?lines=1 endpoint works over both
existing transports, including when classifier state is unavailable. It
returns status, baud, lines (oldest to newest), and simulated. It does not
require the development API. There is no POST endpoint or remote port/baud
configuration. The existing Android gateway trust model also applies to
these potentially sensitive diagnostic prints.

With motors disconnected, verify that opening the console does not reset
the MCU, prints match the configured baud, both Android transports display
the same tail, unplug/replug recovers, and classification and heartbeat
latency are unaffected. The application update does not install the opt-in
systemd drop-in or edit the environment file automatically.

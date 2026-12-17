# Fault history and troubleshooting

The image enables **persistent, size-limited systemd journals** to make
camera and UART startup failures diagnosable after a restart. Maximum journal
usage: 64 MiB; maximum individual file: 8 MiB; retention target: seven days.

```bash
# Camera/classifier startup and runtime exceptions from current boot:
journalctl -b -u small-item-classifier --no-pager
# Review previous boot's failure evidence:
journalctl -b -1 -u small-item-classifier --no-pager
# Show exactly what firmware expects:
systemctl cat small-item-classifier small-item-boot-ok
# Module, power, and peripheral events:
journalctl -k -b --no-pager
```

The service reports `initializing` and a structured `error` over UART
while the CSI camera is absent (commissioning PR); an MCU communication
heartbeat is healthy **only** when the camera/model capture succeeds. The
MCU receives a distinct timeout or startup failure rather than treating
Linux BOOT_OK as permission to sort.

Do not record image pixels, network credentials, or UART raw payloads in
the journal by default. Logs can still contain user-defined file paths and
exception details; review before sharing them externally.

The configured journal storage cap reduces, but does not eliminate, microSD
write amplification. Keep persistent diagnostic traffic limited to state
transitions and exceptions, not every heartbeat.

# Pi 4 ↔ Feather ESP32 V2 UART bench validation

Observed 2026-11-18 Pacific time (Pi logs 2026-11-19 UTC). Operator supplied
systemd logs and Arduino Serial Monitor screenshots. This is a record of
the original bench sketch, not a new test of this PR or a sorting-accuracy claim.

The custom image exposed ttyAMA0 and ttyS0 and the DT primary alias
/soc/serial@7e201000 matched ttyAMA0. GPIO14/15 were TXD0/RXD0. The
classifier failed ten starts because /dev/serial0 was absent. Installing
the local udev rule and triggering ttyAMA0 created the alias. Restarting
the service produced localized_hsv READY and periodic heartbeats.

Observed bidirectional status (seq 720, ready true), synthetic self-test
(seq 721, PASS class 1), manual and periodic live results, sequence
correlation in the observed exchanges, and UNKNOWN / reject reporting.

| Seq | Label | Score | Inference ms | Pi elapsed ms |
| --- | --- | ---: | ---: | ---: |
| 722 | green | 0.359 | 6.23 | 9.68 |
| 723 | UNKNOWN (multiple_objects) | 0 | 6.09 | 9.77 |
| 724 | green | 0.3715 | 9.67 | 12.81 |
| 725 | UNKNOWN (multiple_objects) | 0 | 8.62 | 13.22 |

Mean inference 7.65 ms; mean Pi elapsed 11.37 ms (n=4). Excludes UART
and request scheduling. Scores are backend-dependent quality, not calibrated
probabilities. Detection accuracy is not established. One invalid JSON
warning at startup was observed, but its cause was not proven.

Not yet validated: reboot persistence, heartbeat timeout/reconnection,
BOOT_OK, wake/halt, stale-result rejection on physical hardware, or sorting
accuracy. No motor actuation was part of the bench sketch.

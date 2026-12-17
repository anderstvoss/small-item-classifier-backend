# Direct offline simulation evidence — 2026-11-10

## Provenance and scope

- Target: historical development snapshot; not the current source-only revision.
- Host: Debian GNU/Linux 13 (trixie), x86-64; GNU C++ 14.2.0; Python 3.13.5; OpenCV 4.13.0; NumPy 2.3.5; pytest 9.0.2.
- Executed **directly inside a Linux container using g++ and pytest**, not through GitHub Actions.
- C++ native tests compiled with `-std=c++17 -O0 -g -Wall -Wextra -Wpedantic -fsanitize=address,undefined -fno-omit-frame-pointer`.
- The Pi power GPIO helper and `test_power.cpp`, MCU `hardware_sim.cpp`, and PTY `pty_peer.cpp` were copied from the merged GitHub sources. Their local `git hash-object` values matched the GitHub blob SHAs (`854d385b`, `a5a99517`, `3ef22c16`, and `47400e36`, respectively).
- **Important limitation:** the container cannot access the network and lacks ArduinoJson 7 and PySerial. The MCU client implementation and Pi classifier sources were reconstructed from GitHub text into local files; the C++ client was compiled against a small **local json-c-backed compatibility adapter** exposing the ArduinoJson methods it uses, and the Pi runtime used a **local POSIX PTY serial adapter**. Consequently the direct UART tests exercise the same protocol/state-machine logic, but **are not byte-for-byte dependency-equivalent to the real native CMake/ArduinoJson build or installed PySerial runtime**. Their behavior is not evidence of full ArduinoJson/PySerial compatibility or Pi hardware readiness.

## Direct execution and outcomes

| Test | Invocation | Outcome |
|---|---|---|
| Open-drain wake/shutdown GPIO simulation | `g++ ... -I. test_power.cpp -o test_power && ./test_power` | **PASS** |
| MCU UART FIFO, framing, malformed messages, sequence matching, heartbeat, reconnect and deadline simulation | `g++ ... -I. ClassifierLink.cpp hardware_sim.cpp -ljson-c -o uart_hardware_sim && ./uart_hardware_sim` | **PASS** |
| Python image replay ↔ C++ MCU peer over real Linux PTYs | `g++ ... -I. ClassifierLink.cpp pty_peer.cpp -ljson-c -o pi_mcu_peer && SIC_MCU_PEER=./pi_mcu_peer pytest -q -s test_pty_integration.py` | **PASS**, 1 test, `seq=3 class=1` on baseline; `seq=2 class=1` after correction |
| Offline synthetic-red classifier self-test | `python` imports `make_classifier`/`synthetic_self_test` with `load_config()` | **PASS**, red = class 1 |
| Targeted class-map reset regression against merged main | `g++ ... ClassifierLink.cpp test_classmap_clear.cpp -ljson-c && ./test_classmap_clear` | **FAIL** as expected: ID clear produced ASCII 48 instead of NUL |
| Targeted class-map reset regression after local one-character fix | Same C++ test with `'\\0'` replaced by `'\0'` | **PASS** |
| Full four-stage direct simulation after local fix | Same commands, address/UB sanitizers enabled | **PASS** (all four test groups) |

**Baseline compiler diagnostics:**

```text
ClassifierLink.cpp:188:27: warning: multi-character character constant [-Wmultichar]
    else classMapId_[0] = '\\0';
ClassifierLink.cpp:188:27: warning: overflow in conversion from 'int' to 'char' changes value from '23600' to '48' [-Woverflow]
```

The defect is in `mcu/lib/ClassifierLink/src/ClassifierLink.cpp`. After a `READY` frame without `class_map_id`, a two-character constant `'\\0'` was assigned to the first character instead of a NUL terminator. This PR corrects the literal, adds a regression case to the **upstream C++ simulator**, and enables `-Werror=multichar` for the native library build.

**After the fix:**

```text
PASS: classMapId cleared on map-less READY
PASS: Pi wake/shutdown open-drain pulse and GPIO interlock simulation
PASS: GPIO boot gating, UART framing, JSON, seq, UNKNOWN, session rollover, RX overflow, heartbeat, deadlines, transport fault
PASS: real Pi Python replay to native simulated MCU UART seq=2 class=1
1 passed in 0.98s
PASS: {'type': 'self_test', 'v': 1, 'ok': True, 'class_id': 1, 'expected_class_id': 1, 'backend': 'localized_hsv'}
OVERALL: All four direct-simulation groups completed.
```

## Unverified and reproducibility notes

These simulations **do not** validate the Pi4's EEPROM GPIO3 wake, actual GPIO voltage, CSI camera optics/exposure, board-level UART electrical behavior, actuation, Android/Arduino board firmware execution, or the live SD image boot. No motor outputs were driven or simulated.

For an exact native test on an Internet-enabled Linux developer machine, build against the real pinned ArduinoJson 7.4.3 dependency, then run the repository's test targets:

```bash
cmake -S mcu -B mcu/build -DCMAKE_BUILD_TYPE=Debug
cmake --build mcu/build --parallel
ctest --test-dir mcu/build --output-on-failure
python3 -m pip install -e '.[dev]'
SIC_MCU_PEER=mcu/build/pi_mcu_peer python3 -m pytest -q mcu/tests/test_pty_integration.py
```

Those **exact dependency** commands were *not run* in the isolated container; the local compatibility test is documented above instead. GitHub Actions separately exercises ArduinoJson via its pinned CMake dependency and compiles the MCU firmware for each target.

This evidence note does not depend on, inspect, include or link to code from the separate ME102B project.

# Pi power GPIO control from an MCU (optional module)

This module is a hardware-independent helper for the **already powered**
Raspberry Pi 4's *halt/wake* signals, not a 5 V power supply switch.

- Pi BCM3 / header physical pin 5, **PWR_ON**: brief active-low
  open-drain pulse wakes a halted Pi 4 with EEPROM `WAKE_ON_GPIO=1`.
- Pi BCM17 / header physical pin 11, **PWR_OFF**: brief active-low
  open-drain pulse, when the Pi image configures `gpio-shutdown`, requests
  a graceful Linux shutdown.
- BOOT_OK Pi BCM23 / header physical pin 16: distinct MCU input, whose
  high level indicates Linux boot milestone, not camera readiness.

Do not power-cycle or remove 5 V automatically. If controlling a 5 V rail,
use a separate electrically validated high-side switching system with a
**real shutdown-complete indication**. BOOT_OK falling is not by itself
proof that shutdown has finished.

## Power-control API

```cpp
class ArduinoOpenDrain : public sic::OpenDrainOutput {
 public:
  explicit ArduinoOpenDrain(uint8_t pin) : pin_(pin) { pinMode(pin_, INPUT); }
  void pullLow(bool enabled) override {
    if (enabled) {
      digitalWrite(pin_, LOW);
      pinMode(pin_, OUTPUT);
    } else {
      pinMode(pin_, INPUT); // high impedance, never actively drive HIGH
    }
  }
 private:
  uint8_t pin_;
};

ArduinoOpenDrain wake(pinWake);
ArduinoOpenDrain shutdown(pinShutdown);
sic::PiPowerControl piPower(wake, shutdown, 150, 1000);

// In the user's application state machine, never a motor ISR:
if (user_requested_wake) piPower.requestWake(millis());
if (user_requested_graceful_halt) piPower.requestShutdown(millis());
piPower.poll(millis());
```

Both methods default to a 150 ms active-low pulse. Cooldown prevents pulses
closer than 1000 ms after the preceding pulse completes. Calls are
nonblocking, the wake and shutdown lines are mutually interlocked, and
`release()` immediately leaves both lines floating/high impedance. Only
explicit application commands trigger pulses.

The module intentionally has no knowledge of a particular motor state
machine, feeder, bin routing or other external repository. The application
must guard against requesting shutdown during a critical sort cycle.

**Real-hardware verification needed**: 3.3 V-only signaling, appropriate
Pi GPIO pullups/open-drain behavior, common ground, actual pulse width,
no boot/power pin conflict, EEPROM wake configuration and graceful shutdown.
The bundled host tests emulate GPIO states and a 32-bit wrapping clock,
not the Pi's electrical power domain or CPU execution.

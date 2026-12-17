#pragma once
// Optional GPIO pulse helper independent of the classifier protocol and sorter.
// No external firmware dependencies; C++17 only.
#include <stdint.h>

namespace sic {

class OpenDrainOutput {
 public:
  virtual ~OpenDrainOutput() = default;
  // true = actively pull GPIO LOW; false = release to high impedance.
  // Hardware adapter MUST NEVER drive a Pi GPIO high.
  virtual void pullLow(bool enabled) = 0;
};

enum class PowerPulse : uint8_t { None, Wake, Shutdown };

class PiPowerControl {
 public:
  PiPowerControl(OpenDrainOutput& wake, OpenDrainOutput& shutdown,
                 uint16_t pulseMs = 150, uint16_t cooldownMs = 1000)
      : wake_(wake), shutdown_(shutdown),
        pulseMs_(pulseMs), cooldownMs_(cooldownMs) {
    wake_.pullLow(false);
    shutdown_.pullLow(false);
  }

  // Both operations require an explicit external state-machine decision.
  bool requestWake(uint32_t nowMs) { return request(PowerPulse::Wake, nowMs); }
  bool requestShutdown(uint32_t nowMs) { return request(PowerPulse::Shutdown, nowMs); }

  void poll(uint32_t nowMs) {
    if (active_ == PowerPulse::None) return;
    if (uint32_t(nowMs - startedMs_) >= pulseMs_) {
      releaseBoth();
      active_ = PowerPulse::None;
      completedMs_ = nowMs;
      hasCompleted_ = true;
    }
  }

  void release() {
    releaseBoth();
    active_ = PowerPulse::None;
  }

  bool pulsing() const { return active_ != PowerPulse::None; }
  PowerPulse active() const { return active_; }

 private:
  bool request(PowerPulse kind, uint32_t nowMs) {
    if (pulseMs_ < 50 || pulseMs_ > 500 || cooldownMs_ < pulseMs_ ||
        active_ != PowerPulse::None) return false;
    if (hasCompleted_ && uint32_t(nowMs - completedMs_) < cooldownMs_) return false;
    releaseBoth();
    (kind == PowerPulse::Wake ? wake_ : shutdown_).pullLow(true);
    active_ = kind;
    startedMs_ = nowMs;
    return true;
  }

  void releaseBoth() {
    wake_.pullLow(false);
    shutdown_.pullLow(false);
  }

  OpenDrainOutput& wake_;
  OpenDrainOutput& shutdown_;
  uint16_t pulseMs_;
  uint16_t cooldownMs_;
  PowerPulse active_ = PowerPulse::None;
  uint32_t startedMs_ = 0;
  uint32_t completedMs_ = 0;
  bool hasCompleted_ = false;
};

} // namespace sic

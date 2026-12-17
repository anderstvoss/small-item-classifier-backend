#include <PiPowerControl.h>
#include <cassert>
#include <cstdint>
#include <iostream>

struct MockDrain : sic::OpenDrainOutput {
  bool low = false;
  unsigned writes = 0;
  void pullLow(bool state) override { low = state; ++writes; }
};

int main() {
  MockDrain wake, off;
  sic::PiPowerControl control(wake, off, 150, 1000);
  assert(!wake.low && !off.low);
  assert(control.requestWake(100));
  assert(wake.low && !off.low);
  assert(!control.requestShutdown(110)); // Cannot drive both controls.
  control.poll(249);
  assert(wake.low);
  control.poll(250);
  assert(!wake.low && !off.low && !control.pulsing());
  assert(!control.requestShutdown(251)); // Inter-pulse cooldown.
  assert(control.requestShutdown(1250));
  assert(!wake.low && off.low);
  control.poll(1400);
  assert(!off.low);
  // test counter rollover, while maintaining cooldown.
  sic::PiPowerControl rolling(wake, off, 150, 1000);
  constexpr uint32_t t0 = 0xfffffff0u;
  assert(rolling.requestWake(t0));
  rolling.poll(t0 + 149u);
  assert(wake.low);
  rolling.poll(t0 + 150u);
  assert(!wake.low);
  assert(!rolling.requestShutdown(t0 + 151u));
  assert(rolling.requestShutdown(t0 + 1150u));
  assert(off.low && !wake.low);
  rolling.release(); // Emergency high-Z; release never asserts a different pin.
  assert(!wake.low && !off.low && !rolling.pulsing());
  sic::PiPowerControl invalid(wake, off, 20, 500);
  assert(!invalid.requestWake(1));
  std::cout << "PASS: Pi wake/shutdown open-drain pulse and GPIO interlock simulation\n";
}

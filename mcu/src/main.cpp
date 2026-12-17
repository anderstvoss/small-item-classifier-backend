// Example only: prints results to the MCU's USB/console port. NO motor commands.
// Independently reusable ClassifierLink has no relationship to any external firmware.
#include <Arduino.h>
#include <ClassifierLink.h>

#if defined(SIC_FEATHER_ESP32_V2)
static constexpr int kBootOkPin = 27, kWakePin = 33, kShutdownPin = 32;
static constexpr int kRxPin = 7, kTxPin = 8;
HardwareSerial piSerial(1);
#elif defined(SIC_PICO_RP2040)
static constexpr int kBootOkPin = 2, kWakePin = 3, kShutdownPin = 4;
auto& piSerial = Serial1;
#elif defined(SIC_FEATHER_RP2040)
static constexpr int kBootOkPin = 7, kWakePin = 8, kShutdownPin = 9;
auto& piSerial = Serial1;
#else
#error "Select one supported board profile in platformio.ini."
#endif

class ArduinoUart final : public sic::ByteStream {
 public:
  int available() override { return piSerial.available(); }
  int readByte() override { return piSerial.read(); }
  bool writeBytes(const uint8_t* bytes, size_t len) override {
    return piSerial.write(bytes, len) == len;
  }
};

ArduinoUart adapter;
sic::Client classifier(adapter);
uint32_t lastRequest = 0;
bool commissioningRequested = false;

static void observe(void*, const sic::Event& event) {
  switch (event.kind) {
    case sic::EventKind::Ready:
      Serial.println("SIC ready; UART protocol v1");
      break;
    case sic::EventKind::Result:
      Serial.printf("SIC result seq=%lu class=%u quality=%.3f\n",
                    static_cast<unsigned long>(event.result.sequence),
                    event.result.classId, event.result.score);
      // Application integration point: forward event.result to YOUR state machine.
      // Do not actuate on classId==0, expired or faulted results.
      break;
    case sic::EventKind::Fault:
      Serial.printf("SIC fault=%u; motors remain application-inhibited\n",
                    static_cast<unsigned>(event.fault));
      break;
    case sic::EventKind::StartupError:
      Serial.printf("SIC startup/diagnostic error: %s\n", event.detail);
      break;
    case sic::EventKind::Status:
      Serial.printf("SIC Pi status: camera-ready=%s, error=%s\n",
                    event.ok ? "yes" : "no", event.detail);
      break;
    case sic::EventKind::SelfTest:
      Serial.printf("SIC camera-free self-test: %s, class=%u\n",
                    event.ok ? "PASS" : "FAIL", event.result.classId);
      break;
    default: break;
  }
}

void setup() {
  Serial.begin(115200);
  pinMode(kBootOkPin, INPUT_PULLDOWN);  // External pull-down recommended.
  // Default safe, high-Z open-drain outputs. No automatic power pulses.
  pinMode(kWakePin, INPUT);
  pinMode(kShutdownPin, INPUT);
#if defined(SIC_FEATHER_ESP32_V2)
  piSerial.begin(115200, SERIAL_8N1, kRxPin, kTxPin);
#else
  piSerial.setTX(0);
  piSerial.setRX(1);
  piSerial.begin(115200);
#endif
  classifier.setObserver(observe);
  Serial.println("SIC MCU UART demo booted");
}

void loop() {
  const uint32_t now = millis();
  const bool bootOk = digitalRead(kBootOkPin) == HIGH;
  classifier.setBootOk(bootOk, now);
  classifier.poll(now);
  if (!bootOk) commissioningRequested = false;
  // Ask for diagnostics once per Pi boot, even if its camera is unavailable.
  if (bootOk && !commissioningRequested) {
    classifier.requestStatus();
    classifier.requestSelfTest();
    commissioningRequested = true;
  }
  // Demonstration cadence only; real machine schedules this at inspection.
  if (classifier.ready() && uint32_t(now - lastRequest) >= 3000) {
    if (classifier.requestClassification(now, 750)) lastRequest = now;
  }
  sic::Result result;
  if (classifier.takeResult(result)) {
    // Optional polling API for a scheduler; observe() above is event-driven.
    // Do not issue two motor actions by consuming both interfaces.
  }
}

#pragma once
// Self-contained MCU-side protocol interface; deliberately independent of motor firmware.
// Pure C++17 core. Only implementation dependency is ArduinoJson 7.x.
#include <stddef.h>
#include <stdint.h>

namespace sic {

static constexpr size_t kMaxFrameBytes = 512;  // Includes newline, as on the Pi.
static constexpr uint8_t kProtocolVersion = 1;

enum class State : uint8_t { Offline, Handshake, Ready, WaitingResult, Fault };
enum class EventKind : uint8_t { Offline, Ready, Heartbeat, Result, Fault, StartupError, Status, SelfTest };
enum class Fault : uint8_t {
  None, Framing, Json, Protocol, HeartbeatTimeout, RequestTimeout,
  RemoteError, SessionChanged, Transport
};

struct Result {
  uint32_t sequence = 0;
  uint16_t classId = 0;    // 0 = UNKNOWN / rejection
  float score = 0.0f;      // Backend-specific quality, NOT a calibrated probability.
};

struct Event {
  EventKind kind = EventKind::Offline;
  Fault fault = Fault::None;
  Result result{};
  bool ok = false;          // status.ready or self_test.ok
  char detail[64] = {};     // bounded error/backend string, never a dangling JSON pointer
};

struct Statistics {
  uint32_t receivedFrames = 0;
  uint32_t malformedFrames = 0;
  uint32_t rejectedResults = 0;
  uint32_t completedResults = 0;
};

// Implement this adapter for Arduino HardwareSerial, ESP-IDF, Pico SDK,
// POSIX serial ports, or a deterministic simulated UART peripheral.
class ByteStream {
 public:
  virtual ~ByteStream() = default;
  virtual int available() = 0;
  virtual int readByte() = 0;  // -1 if no data
  virtual bool writeBytes(const uint8_t* bytes, size_t length) = 0;
};

class Client {
 public:
  using Observer = void (*)(void* context, const Event&);
  explicit Client(ByteStream& stream) : uart_(stream) {}

  void setObserver(Observer observer, void* context = nullptr) {
    observer_ = observer; context_ = context;
  }

  // Call from the MCU's ordinary task loop. Wrap-safe unsigned millisecond time.
  // At most 256 RX bytes are processed in one invocation to bound CPU consumption.
  void poll(uint32_t nowMs);
  void setBootOk(bool high, uint32_t nowMs);
  bool requestClassification(uint32_t nowMs, uint32_t timeoutMs = 750);
  // Diagnostic calls are independent of the motor state. They do not enable actuation.
  bool requestStatus();
  bool requestSelfTest();
  bool takeResult(Result& out);
  State state() const { return state_; }
  Fault lastFault() const { return fault_; }
  bool ready() const { return state_ == State::Ready; }
  const char* bootId() const { return bootId_; }
  Statistics stats() const { return stats_; }
  // Optional fail-closed class-to-bin schema check (12 hex digits from Pi).
  bool requireClassMap(const char* id);
  const char* classMapId() const { return classMapId_; }
  void reset(uint32_t nowMs);

 private:
  void consume(uint8_t byte, uint32_t nowMs);
  void parseFrame(uint32_t nowMs);
  void publish(EventKind kind, Fault fault = Fault::None, Result result = {});
  void fail(Fault fault);
  bool sendHello(uint32_t nowMs);
  bool sendRequest(const char* command, uint32_t sequence);
  uint32_t nextSequence();

  ByteStream& uart_;
  Observer observer_ = nullptr;
  void* context_ = nullptr;
  State state_ = State::Offline;
  Fault fault_ = Fault::None;
  bool bootOk_ = false;
  char bootId_[25] = {};
  char classMapId_[13] = {};
  char requiredClassMap_[13] = {};
  char buffer_[kMaxFrameBytes + 1] = {};
  size_t used_ = 0;
  bool discard_ = false;
  bool resultPending_ = false;
  Result result_{};
  uint32_t sequence_ = 0;
  uint32_t helloSeq_ = 0;
  uint32_t pendingSeq_ = 0;
  uint32_t statusSeq_ = 0;
  uint32_t selfTestSeq_ = 0;
  uint32_t requestStartMs_ = 0;
  uint32_t requestTimeoutMs_ = 750;
  uint32_t lastHeartbeatMs_ = 0;
  uint32_t lastHandshakeMs_ = 0;
  Statistics stats_{};
};
} // namespace sic

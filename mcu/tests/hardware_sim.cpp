// Deterministic hardware-UART FIFO + GPIO level + clock simulator.
// Tests REAL compiled client/ArduinoJson code, no Arduino boards required.
#include <ClassifierLink.h>
#include <cassert>
#include <cstdint>
#include <deque>
#include <iostream>
#include <string>

class SimulatedUart final : public sic::ByteStream {
 public:
  std::deque<uint8_t> receiveFifo;
  std::string transmitFifo;
  bool failWrites = false;
  int available() override { return static_cast<int>(receiveFifo.size()); }
  int readByte() override {
    if (receiveFifo.empty()) return -1;
    int value = receiveFifo.front(); receiveFifo.pop_front(); return value;
  }
  bool writeBytes(const uint8_t* bytes, size_t length) override {
    if (failWrites) return false;
    transmitFifo.append(reinterpret_cast<const char*>(bytes), length);
    return true;
  }
  void inject(const std::string& bytes) {
    for (unsigned char ch : bytes) receiveFifo.push_back(ch);
  }
  void drain(sic::Client& client, uint32_t now) {
    while (!receiveFifo.empty()) client.poll(now);
  }
};
static void ready(SimulatedUart& uart, sic::Client& client, uint32_t now,
                  const char* id = "abc123") {
  client.setBootOk(true, now);
  client.poll(now);
  assert(uart.transmitFifo.find("\"hello\"") != std::string::npos);
  uart.inject(std::string("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"") + id + "\"}\n");
  uart.drain(client, now + 1);
  assert(client.ready());
}
int main() {
  {
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 50);
    assert(client.requestClassification(52, 750));
    auto sent = uart.transmitFifo;
    assert(sent.find("\"classify\"") != std::string::npos);
    // Sequence 1 used by HELLO; classifier request sequence is 2.
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":3,\"score\":0.95}\n");
    uart.drain(client, 60);
    sic::Result result;
    assert(client.takeResult(result) && result.sequence == 2 && result.classId == 3);
    assert(!client.takeResult(result));
    assert(client.stats().completedResults == 1);
    assert(client.requestClassification(70));
    // Stale sequence must not satisfy current request.
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":6,\"score\":0.8}\n");
    uart.drain(client, 71);
    assert(!client.takeResult(result));
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":3,\"class_id\":0,\"score\":0.0}\n");
    uart.drain(client, 75);
    assert(client.takeResult(result) && result.classId == 0);
    // Boot ID change invalidates pending request/session.
    assert(client.requestClassification(85));
    uart.inject("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"new123\"}\n");
    uart.drain(client, 86);
    assert(client.ready() && !client.takeResult(result));
    client.setBootOk(false, 90);
    assert(client.state() == sic::State::Offline);
  }
  {
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 1000);
    uart.inject(std::string(600, 'X') + "\n");
    uart.drain(client, 1001);
    assert(client.stats().malformedFrames == 1);
    // Re-sync after corruption and parse a valid heartbeat.
    uart.inject("{\"type\":\"heartbeat\",\"v\":1,\"boot_id\":\"abc123\",\"state\":\"ready\"}\n");
    uart.drain(client, 1200);
    assert(client.ready());
    client.poll(4202);
    assert(client.state() == sic::State::Fault ||
           client.state() == sic::State::Handshake);
    assert(!client.requestClassification(4203));
  }
  {
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 20);
    assert(client.requestClassification(30, 100));
    client.poll(131);
    assert(client.state() == sic::State::Fault || client.state() == sic::State::Handshake);
    sic::Result result;
    assert(!client.takeResult(result)); // test timeout invalidation
  }
  {
    SimulatedUart uart;
    sic::Client client(uart);
    uart.failWrites = true;
    client.setBootOk(true, 1);
    client.poll(1);
    assert(client.lastFault() == sic::Fault::Transport);
  }
  {
    SimulatedUart uart;
    sic::Client client(uart);
    assert(client.requireClassMap("0123456789ab"));
    client.setBootOk(true, 10);
    client.poll(10);
    uart.inject("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"abc123\",\"class_map_id\":\"0123456789ab\"}\n");
    uart.drain(client, 11);
    assert(client.ready());
    assert(client.requestClassification(12));
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":1,\"score\":0.9,\"class_map_id\":\"badbadbadbad\"}\n");
    uart.drain(client, 13);
    sic::Result result;
    assert(!client.takeResult(result));
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":1,\"score\":0.9,\"class_map_id\":\"0123456789ab\"}\n");
    uart.drain(client, 14);
    assert(client.takeResult(result) && result.classId == 1);
  }
  {
    struct Observed {
      bool statusSeen = false;
      bool statusOk = true;
      bool selfTestSeen = false;
      bool selfTestOk = false;
      bool startupError = false;
    } observed;
    SimulatedUart uart;
    sic::Client client(uart);
    client.setObserver([](void* context, const sic::Event& event) {
      auto& state = *static_cast<Observed*>(context);
      if (event.kind == sic::EventKind::Status) {
        state.statusSeen = true;
        state.statusOk = event.ok;
      }
      if (event.kind == sic::EventKind::SelfTest) {
        state.selfTestSeen = true;
        state.selfTestOk = event.ok && event.result.classId == 1;
      }
      if (event.kind == sic::EventKind::StartupError) state.startupError = true;
    }, &observed);
    client.setBootOk(true, 10);
    client.poll(10);
    assert(client.requestStatus());    // seq 2
    assert(client.requestSelfTest());  // seq 3
    uart.inject("{\"type\":\"status\",\"v\":1,\"seq\":2,\"ready\":false,\"error\":\"camera_missing\"}\n");
    uart.inject("{\"type\":\"self_test\",\"v\":1,\"seq\":3,\"ok\":true,\"class_id\":1,\"backend\":\"localized_hsv\"}\n");
    uart.drain(client, 11);
    assert(observed.statusSeen && !observed.statusOk);
    assert(observed.selfTestSeen && observed.selfTestOk);
    uart.inject("{\"type\":\"status\",\"v\":1,\"seq\":999,\"ready\":true}\n");
    uart.drain(client, 12);
    assert(!observed.statusOk); // stale diagnostics cannot flip a status
  }
  {
    // Regression: a new READY without class_map_id must remove the old map.
    SimulatedUart uart;
    sic::Client client(uart);
    client.setBootOk(true, 200);
    client.poll(200);
    uart.inject("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"first\",\"class_map_id\":\"0123456789ab\"}\n");
    uart.drain(client, 201);
    assert(std::string(client.classMapId()) == "0123456789ab");
    uart.inject("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"second\"}\n");
    uart.drain(client, 202);
    assert(client.ready());
    assert(client.classMapId()[0] == '\0');
  }
  {
    // A response buffered past its deadline must never publish/return a result.
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 20);
    assert(client.requestClassification(30, 100));
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":1,\"score\":0.9}\n");
    uart.drain(client, 131);
    sic::Result result;
    assert(!client.takeResult(result) && client.stats().completedResults == 0);
  }
  {
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 20);
    assert(client.requestClassification(30, 5000));
    uart.inject("{\"type\":\"heartbeat\",\"v\":1,\"boot_id\":\"abc123\",\"state\":\"ready\"}\n");
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":1,\"score\":0.9}\n");
    uart.drain(client, 3022);
    sic::Result result;
    assert(!client.takeResult(result));
  }
  {
    // A duplicate READY for the same session must not cancel an outstanding request.
    SimulatedUart uart;
    sic::Client client(uart);
    ready(uart, client, 20);
    assert(client.requestClassification(30));
    uart.inject("{\"type\":\"ready\",\"v\":1,\"boot_id\":\"abc123\"}\n");
    uart.drain(client, 31);
    uart.inject("{\"type\":\"result\",\"v\":1,\"seq\":2,\"class_id\":1,\"score\":0.9}\n");
    uart.drain(client, 32);
    sic::Result result;
    assert(client.takeResult(result));
  }
  std::cout << "PASS: GPIO boot gating, UART framing, JSON, seq, UNKNOWN, "
               "session rollover, RX overflow, heartbeat, deadlines, transport fault\n";
}

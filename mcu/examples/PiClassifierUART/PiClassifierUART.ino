/* PiClassifierUART.ino | Adafruit Feather ESP32 V2
 * Small Item Classifier UART protocol v1 (115200, 8N1, LF JSON).
 * Install ArduinoJson 7.x (repository pins 7.4.3).
 * Pi physical pin 8 (TX) -> Feather RX / GPIO7
 * Pi physical pin 10 (RX) <- Feather TX / GPIO8
 * Pi physical pin 6 (GND) -- Feather GND
 * Optional Pi physical pin 16 (BOOT_OK) -> Feather GPIO27.
 * USB Serial Monitor at 115200: h help, p ping, s status,
 * t synthetic self-test, c classify, a toggle auto-classify.
 * Commissioning only: no motor outputs or Pi power control.
 */
#include <Arduino.h>
#include <ArduinoJson.h>
#include <cstring>
#include <cstdio>
#include <cmath>

constexpr int PI_RX = 7, PI_TX = 8, BOOT_OK_PIN = 27;
constexpr bool USE_BOOT_OK = false; // true only after GPIO27 is wired
constexpr uint32_t BAUD = 115200, HEARTBEAT_TIMEOUT = 3000;
constexpr uint32_t CLASSIFY_TIMEOUT = 750, HELLO_INTERVAL = 1000;
constexpr uint32_t AUTO_INTERVAL = 3000, DIAG_TIMEOUT = 5000;
constexpr size_t MAX_FRAME = 512; // includes LF
HardwareSerial piSerial(1);

struct Pending { uint32_t seq = 0; uint32_t started = 0; };
bool startRequest(const char *type, Pending &pending, uint32_t now);
void checkTimeout(Pending &pending, uint32_t now, uint32_t timeout, const char *name);
Pending classification, pingRequest, statusRequest, testRequest;
uint32_t sequence = 0, helloSeq = 0, lastHello = 0;
uint32_t lastHeartbeat = 0, lastAuto = 0;
bool bootAllowed = false, ready = false, autoClassify = false;
char bootId[25] = {}, classMap[13] = {}, routeMap[13] = {};
char frame[MAX_FRAME] = {};
size_t used = 0;
bool discarding = false;

bool elapsed(uint32_t now, uint32_t since, uint32_t duration) {
  return uint32_t(now - since) >= duration;
}
uint32_t nextSeq() {
  if (++sequence > 2147483647u) sequence = 1;
  return sequence;
}
bool sendCommand(const char *type, uint32_t seq) {
  char output[96];
  int n = snprintf(output, sizeof(output), "{\"type\":\"%s\",\"seq\":%lu}\n",
                   type, static_cast<unsigned long>(seq));
  if (n <= 0 || size_t(n) >= sizeof(output)) return false;
  Serial.print("TX "); Serial.print(output);
  return piSerial.write(reinterpret_cast<const uint8_t *>(output), size_t(n)) == size_t(n);
}
void invalidate(const char *reason) {
  if (ready || classification.seq) Serial.printf("LINK NOT READY: %s\n", reason);
  ready = false;
  classification = Pending{};
  bootId[0] = classMap[0] = routeMap[0] = '\0';
}
void sendHello(uint32_t now) {
  lastHello = now;
  helloSeq = nextSeq();
  if (!sendCommand("hello", helloSeq)) Serial.println("UART write failed");
}
bool startRequest(const char *type, Pending &pending, uint32_t now) {
  if (!bootAllowed) { Serial.println("BOOT_OK low; request blocked"); return false; }
  if (pending.seq) { Serial.println("Request already pending"); return false; }
  uint32_t seq = nextSeq();
  if (!sendCommand(type, seq)) { Serial.println("UART write failed"); return false; }
  pending.seq = seq;
  pending.started = now;
  return true;
}
bool requestClassification(uint32_t now) {
  if (!ready || !bootAllowed || elapsed(now, lastHeartbeat, HEARTBEAT_TIMEOUT)) {
    Serial.println("Classification blocked: Pi not ready"); return false;
  }
  return startRequest("classify", classification, now);
}
void checkTimeout(Pending &pending, uint32_t now, uint32_t timeout, const char *name) {
  if (pending.seq && elapsed(now, pending.started, timeout)) {
    Serial.printf("TIMEOUT: %s (seq=%lu)\n", name, static_cast<unsigned long>(pending.seq));
    pending = Pending{};
  }
}
void supervise(uint32_t now) {
  if (ready && elapsed(now, lastHeartbeat, HEARTBEAT_TIMEOUT)) {
    invalidate("heartbeat timeout");
  }
  if (classification.seq && elapsed(now, classification.started, CLASSIFY_TIMEOUT)) {
    Serial.println("TIMEOUT: classification; discard late results");
    invalidate("classification deadline exceeded");
  }
  checkTimeout(pingRequest, now, DIAG_TIMEOUT, "ping");
  checkTimeout(statusRequest, now, DIAG_TIMEOUT, "status");
  checkTimeout(testRequest, now, DIAG_TIMEOUT, "self_test");
}
uint32_t getSeq(JsonObjectConst msg) {
  if (!msg["seq"].is<int32_t>()) return 0;
  int32_t n = msg["seq"].as<int32_t>();
  return n > 0 ? uint32_t(n) : 0;
}
bool validId(const char *id, size_t maxLen) {
  return id && *id && strlen(id) <= maxLen;
}
bool readMap(JsonObjectConst msg, const char *key, const char *&out) {
  if (!msg.containsKey(key)) { out = ""; return true; }
  out = msg[key].as<const char *>();
  if (!out || strlen(out) != 12) return false;
  for (size_t i = 0; i < 12; ++i) {
    char c = out[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f') || (c >= 'A' && c <= 'F'))) return false;
  }
  return true;
}
bool mapsMatch(JsonObjectConst msg) {
  const char *cm, *rm;
  return readMap(msg, "class_map_id", cm) && readMap(msg, "routing_map_id", rm) &&
         strcmp(cm, classMap) == 0 && strcmp(rm, routeMap) == 0;
}

// Future integration point. Values are diagnostic only, not authorized motor commands.
void onClassification(uint16_t classId, const char *label, float score, int32_t binId) {
  Serial.printf("CLASSIFICATION: id=%u label=%s score=%.3f", unsigned(classId), label, score);
  if (binId >= 0) Serial.printf(" suggested_bin=%ld", long(binId));
  Serial.println(classId == 0 ? " [UNKNOWN / REJECT]" : "");
}

void processFrame(uint32_t now) {
  // Deadlines are checked before accepting any buffered response.
  supervise(now);
  JsonDocument doc;
  if (deserializeJson(doc, static_cast<const char *>(frame), used) || !doc.is<JsonObject>()) {
    Serial.println("RX invalid JSON"); return;
  }
  JsonObjectConst msg = doc.as<JsonObjectConst>();
  const char *type = msg["type"].as<const char *>();
  if (!type || !msg["v"].is<int>() || msg["v"].as<int>() != 1) {
    Serial.println("RX invalid protocol version/type"); return;
  }
  Serial.print("RX "); Serial.println(frame);
  if (!bootAllowed) return;
  uint32_t seq = getSeq(msg);
  const char *id = msg["boot_id"].as<const char *>();

  if (!strcmp(type, "ready")) {
    const char *cm, *rm;
    if (!validId(id, 24) || (msg.containsKey("seq") && (!seq || seq != helloSeq)) ||
        !readMap(msg, "class_map_id", cm) || !readMap(msg, "routing_map_id", rm)) return;
    bool changed = !ready || strcmp(id, bootId) || strcmp(cm, classMap) || strcmp(rm, routeMap);
    if (changed) {
      invalidate("new Pi session or mapping");
      strcpy(bootId, id); strcpy(classMap, cm); strcpy(routeMap, rm);
      Serial.printf("PI READY: boot=%s class_map=%s routing_map=%s\n", bootId, classMap, routeMap);
    }
    ready = true;
    lastHeartbeat = now;
    return;
  }
  if (!strcmp(type, "initializing")) {
    invalidate("Pi initializing/retrying camera"); return;
  }
  if (!strcmp(type, "heartbeat")) {
    const char *state = msg["state"] | "";
    if (ready && id && !strcmp(id, bootId) && !strcmp(state, "ready") && mapsMatch(msg)) {
      lastHeartbeat = now;
    } else if (ready) invalidate("heartbeat session/map/state mismatch");
    return;
  }
  if (!strcmp(type, "result")) {
    if (!ready || !classification.seq || seq != classification.seq ||
        (msg.containsKey("boot_id") && (!id || strcmp(id, bootId))) || !mapsMatch(msg)) {
      Serial.println("RESULT ignored: session/map/sequence mismatch or no pending request"); return;
    }
    if (!msg["class_id"].is<uint16_t>() || !msg["score"].is<float>()) {
      invalidate("invalid result fields"); return;
    }
    float score = msg["score"].as<float>();
    if (!std::isfinite(score) || score < 0.0f || score > 1.0f) {
      invalidate("invalid score"); return;
    }
    uint16_t classId = msg["class_id"].as<uint16_t>();
    int32_t binId = msg["bin_id"].is<int32_t>() ? msg["bin_id"].as<int32_t>() : -1;
    classification = Pending{};
    onClassification(classId, msg["label"] | "", score, binId);
    return;
  }
  if (!strcmp(type, "pong") && seq && seq == pingRequest.seq) {
    pingRequest = Pending{}; Serial.println("PING PASS: bidirectional UART works"); return;
  }
  if (!strcmp(type, "status") && seq && seq == statusRequest.seq) {
    statusRequest = Pending{};
    Serial.printf("STATUS: camera_ready=%s backend=%s error=%s\n",
        msg["ready"].is<bool>() ? (msg["ready"].as<bool>() ? "yes" : "no") : "invalid",
        msg["backend"] | "", msg["error"] | "");
    if (ready && (!msg["ready"].is<bool>() || !msg["ready"].as<bool>() ||
        !id || strcmp(id, bootId) || !mapsMatch(msg))) invalidate("status changed");
    return;
  }
  if (!strcmp(type, "self_test") && seq && seq == testRequest.seq) {
    testRequest = Pending{};
    Serial.printf("SELF TEST: %s (class=%ld)\n",
        msg["ok"].is<bool>() ? (msg["ok"].as<bool>() ? "PASS" : "FAIL") : "INVALID",
        long(msg["class_id"] | -1));
    return;
  }
  if (!strcmp(type, "error")) {
    const char *code = msg["code"] | "unknown";
    Serial.printf("PI ERROR: %s %s\n", code, msg["detail"] | "");
    if (seq && seq == pingRequest.seq) pingRequest = Pending{};
    if (seq && seq == statusRequest.seq) statusRequest = Pending{};
    if (seq && seq == testRequest.seq) testRequest = Pending{};
    if ((seq && seq == classification.seq) || !strcmp(code, "initialization_failed") ||
        !strcmp(code, "camera_failure") || !strcmp(code, "classifier_failure")) invalidate(code);
  }
}
void receivePi() {
  // Bound work per loop and discard an entire oversized frame through LF.
  for (size_t i = 0; i < 256 && piSerial.available(); ++i) {
    int b = piSerial.read(); if (b < 0) break;
    if (b == '\n') {
      if (discarding) Serial.println("RX oversized frame discarded");
      else if (used) { frame[used] = '\0'; processFrame(millis()); }
      used = 0; discarding = false;
    } else if (!discarding) {
      if (used < MAX_FRAME - 1) frame[used++] = char(b);
      else { used = 0; discarding = true; }
    }
  }
}
void showHelp() {
  Serial.println("h=help p=ping s=status t=self_test c=classify a=toggle auto (3 s)");
  Serial.println("Classification never drives a motor in this sketch.");
}
void receiveConsole() {
  for (size_t i = 0; i < 16 && Serial.available(); ++i) {
    char cmd = char(Serial.read());
    uint32_t now = millis();
    switch (cmd) {
      case 'h': case '?': showHelp(); break;
      case 'p': startRequest("ping", pingRequest, now); break;
      case 's': startRequest("status", statusRequest, now); break;
      case 't': startRequest("self_test", testRequest, now); break;
      case 'c': requestClassification(now); break;
      case 'a': autoClassify = !autoClassify; lastAuto = now;
                Serial.printf("AUTO: %s\n", autoClassify ? "on" : "off"); break;
      case '\r': case '\n': case ' ': break;
      default: Serial.println("Unknown command; use h"); break;
    }
  }
}
void setup() {
  Serial.begin(BAUD);
  if (USE_BOOT_OK) pinMode(BOOT_OK_PIN, INPUT_PULLDOWN);
  piSerial.setRxBufferSize(2048);
  piSerial.begin(BAUD, SERIAL_8N1, PI_RX, PI_TX);
  Serial.println("Pi classifier UART commissioning: ESP32 Feather V2");
  showHelp();
}
void loop() {
  uint32_t now = millis();
  bool allowed = !USE_BOOT_OK || digitalRead(BOOT_OK_PIN) == HIGH;
  if (allowed != bootAllowed) {
    bootAllowed = allowed;
    invalidate(allowed ? "starting link" : "BOOT_OK low");
    pingRequest = statusRequest = testRequest = Pending{};
    helloSeq = 0;
    lastHello = now - HELLO_INTERVAL;
    used = 0; discarding = false;
    // Clear stale bytes from a previous GPIO-indicated boot.
    for (size_t i = 0; i < 2048 && piSerial.available(); ++i) piSerial.read();
    Serial.println(allowed ? "UART enabled" : "BOOT_OK low; UART requests disabled");
  }
  supervise(now);
  receivePi();
  receiveConsole();
  now = millis();
  if (bootAllowed && !ready && elapsed(now, lastHello, HELLO_INTERVAL)) sendHello(now);
  if (autoClassify && ready && !classification.seq && elapsed(now, lastAuto, AUTO_INTERVAL)) {
    lastAuto = now;
    requestClassification(now);
  }
}

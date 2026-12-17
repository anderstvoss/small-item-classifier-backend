/* PiClassifierByteUARTInteractive.ino | Adafruit Feather ESP32 V2
 * Pi byte protocol: P -> K/E; C -> 0..9/E. No line endings on UART1.
 * Pi TX (pin 8) -> GPIO7 RX; Pi RX (pin 10) <- GPIO8 TX; common GND.
 * Both UARTs: 115200 baud; Pi UART: 8N1, 3.3 V.
 * Serial Monitor: h=help, p=ping, c=classify, a=auto, x=cancel,
 * s=status, r=reset after peer restart, !<byte>=raw printable-byte probe.
 * No external libraries, motors, solenoids or power GPIOs.
 */
#include <Arduino.h>

constexpr int PI_RX = 7, PI_TX = 8;
constexpr uint32_t BAUD = 115200, PING_MS = 3000;
constexpr uint32_t CLASS_MS = 60000, AUTO_MS = 5000;
enum Request { IDLE, PING, CLASSIFY, RAW };
Request pending = IDLE;
bool desynced = false, automatic = false, rawNext = false;
bool autoClassNext = false;
uint32_t started = 0, nextAuto = 0;
uint32_t sent = 0, passed = 0, errors = 0, timeouts = 0;
uint32_t cancelled = 0, unexpected = 0, rawReplies = 0;

const char *requestName(Request r) {
  switch (r) {
    case PING: return "ping";
    case CLASSIFY: return "classification";
    case RAW: return "raw";
    default: return "none";
  }
}
void logByte(const char *direction, uint8_t b) {
  Serial.printf("%s 0x%02X", direction, unsigned(b));
  if (b >= 32 && b <= 126) Serial.printf(" '%c'", char(b));
  Serial.println();
}
void fault(const char *reason) {
  pending = IDLE;
  automatic = autoClassNext = false;
  desynced = true;
  Serial.printf("DESYNC: %s. Restart/clear Pi peer, then enter r.\n", reason);
}
void help() {
  Serial.println("h help | p ping | c classify | a auto | x cancel | s status");
  Serial.println("r reset after peer restart | !X raw printable byte X");
  Serial.println("P/C only on Pi wire; no LF. Raw probes require recovery.");
  Serial.println("Do not reset until the Pi cannot send an old reply.");
}
void status() {
  Serial.printf("Pending: %s | link: %s | auto: %s\n", requestName(pending),
                desynced ? "DESYNC" : "no known desync", automatic ? "on" : "off");
  Serial.printf("TX=%lu pass=%lu errors=%lu timeouts=%lu cancelled=%lu unexpected=%lu raw_replies=%lu\n",
                (unsigned long)sent, (unsigned long)passed, (unsigned long)errors,
                (unsigned long)timeouts, (unsigned long)cancelled,
                (unsigned long)unexpected, (unsigned long)rawReplies);
  if (pending != IDLE) Serial.printf("Waiting %lu ms\n", (unsigned long)(millis() - started));
}
bool sendRequest(Request r, uint8_t b) {
  if (desynced || pending != IDLE) {
    Serial.println("Blocked: recover link or wait for pending request.");
    return false;
  }
  started = millis();
  pending = r;
  logByte("TX", b);
  if (Serial1.write(b) != 1) {
    ++errors;
    fault("UART write failed");
    return false;
  }
  ++sent;
  return true;
}
void checkTimeout() {
  if (pending == IDLE) return;
  uint32_t limit = pending == CLASSIFY ? CLASS_MS : PING_MS;
  if (uint32_t(millis() - started) >= limit) {
    Serial.printf("TIMEOUT: %s after %lu ms\n", requestName(pending), (unsigned long)limit);
    ++timeouts;
    fault("reply may still arrive");
  }
}
void receivePi() {
  for (unsigned i = 0; i < 64 && Serial1.available(); ++i) {
    checkTimeout();
    int value = Serial1.read();
    if (value < 0) break;
    uint8_t b = uint8_t(value);
    logByte("RX", b);
    if (pending == IDLE) {
      ++unexpected;
      fault("unsolicited or late byte");
      continue;
    }
    Request r = pending;
    uint32_t latency = millis() - started;
    pending = IDLE;
    if (r == RAW) {
      ++rawReplies;
      Serial.printf("RAW reply [%lu ms]\n", (unsigned long)latency);
      fault("raw probe has unknown reply semantics");
    } else if (b == 'E') {
      ++errors;
      automatic = autoClassNext = false;
      Serial.printf("PI ERROR: %s [%lu ms]\n", requestName(r), (unsigned long)latency);
    } else if ((r == PING && b == 'K') || (r == CLASSIFY && b >= '0' && b <= '9')) {
      ++passed;
      if (r == PING) Serial.printf("PASS: Pi ready [%lu ms]\n", (unsigned long)latency);
      else Serial.printf("PASS: class %u%s [%lu ms]\n", unsigned(b - '0'),
                         b == '0' ? " (unknown/reject)" : "", (unsigned long)latency);
      if (automatic) {
        autoClassNext = r == PING;
        nextAuto = millis() + (autoClassNext ? 0 : AUTO_MS);
      }
    } else {
      ++unexpected;
      fault("unexpected reply for pending request");
    }
  }
}
void console() {
  for (unsigned i = 0; i < 32 && Serial.available(); ++i) {
    int v = Serial.read();
    if (v < 0) break;
    char c = char(v);
    if (c == '\r' || c == '\n') continue;
    if (rawNext) {
      rawNext = false;
      if (c == 'P' || c == 'C') Serial.println("Use p/c for protocol commands.");
      else if (v >= 32 && v <= 126 && !automatic) sendRequest(RAW, uint8_t(v));
      else Serial.println("Raw probe requires manual mode and a printable byte.");
      continue;
    }
    switch (c) {
      case 'h': case '?': help(); break;
      case 's': status(); break;
      case 'p': case 'c':
        if (automatic) Serial.println("Disable auto first.");
        else sendRequest(c == 'p' ? PING : CLASSIFY, c == 'p' ? 'P' : 'C');
        break;
      case 'a':
        if (automatic) { automatic = autoClassNext = false; Serial.println("AUTO off"); }
        else if (desynced || pending != IDLE) Serial.println("AUTO blocked: link fault or pending request.");
        else { automatic = true; autoClassNext = false; nextAuto = millis(); Serial.println("AUTO on"); }
        break;
      case 'x':
        if (pending != IDLE) { ++cancelled; fault("local cancellation does not cancel Pi work"); }
        else { automatic = autoClassNext = false; Serial.println("No pending request; AUTO off"); }
        break;
      case 'r':
        if (pending != IDLE || automatic || Serial1.available()) {
          Serial.println("Reset blocked: cancel/stop auto and drain RX first.");
        } else {
          desynced = false;
          Serial.println("Local reset: operator asserts Pi restarted/cleared; ping with p.");
        }
        break;
      case '!': rawNext = true; break;
      case ' ': break;
      default: Serial.println("Unknown command; enter h"); break;
    }
  }
}
void setup() {
  Serial.begin(BAUD);
  Serial1.begin(BAUD, SERIAL_8N1, PI_RX, PI_TX);
  Serial.println("Interactive Pi byte UART test (manual mode)");
  help();
}
void loop() {
  checkTimeout();
  receivePi();
  console();
  if (automatic && !desynced && pending == IDLE && Serial1.available() == 0 &&
      int32_t(millis() - nextAuto) >= 0) {
    sendRequest(autoClassNext ? CLASSIFY : PING, autoClassNext ? 'C' : 'P');
  }
}

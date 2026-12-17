/*
 * PiClassifierByteUART.ino - Adafruit Feather ESP32 V2
 * Pi TX (header 8)  -> Feather RX / GPIO7
 * Pi RX (header 10) <- Feather TX / GPIO8
 * Pi GND (header 6) -- Feather GND
 *
 * Pi: serial.protocol: byte
 * USB Serial Monitor: 115200 baud
 * Automatic UART test only; no motors or solenoids.
 */
#include <Arduino.h>

#define PI_RX 7
#define PI_TX 8

const unsigned long RESPONSE_TIMEOUT = 3000;
const unsigned long CLASSIFICATION_TIMEOUT = 60000;
const unsigned long SORT_INTERVAL = 5000;
const unsigned long FAULT_RETRY = 3000;

enum State {
  PING_PI,
  WAIT_PING,
  REQUEST_CLASS,
  WAIT_CLASS,
  SIMULATED_SORT,
  PI_FAULT
};

State state = PING_PI;
unsigned long stateTime = 0;
int classification = 0;

// UART commands
void pingPi() {
  Serial1.write('P');
}

void sortContent() {
  Serial1.write('C');
}

// Read available UART bytes without waiting.
// Return the last valid reply, or '\0' if there is none.
char parsePiResponse() {
  char reply = '\0';

  while (Serial1.available()) {
    char message = Serial1.read();
    if (message == 'K' || message == 'E' ||
        (message >= '0' && message <= '9')) {
      reply = message;
    }
  }

  return reply;
}

void setup() {
  Serial.begin(115200);
  Serial1.begin(115200, SERIAL_8N1, PI_RX, PI_TX);
  Serial.println("Pi single-byte UART test starting");
}

void loop() {
  // Poll in every state so old replies are discarded before a new request.
  char reply = parsePiResponse();
  unsigned long now = millis();

  switch (state) {
    case PING_PI:
      pingPi();
      stateTime = now;
      state = WAIT_PING;
      break;

    case WAIT_PING:
      if (reply == 'K') {
        Serial.println("Pi communications OK");
        state = REQUEST_CLASS;
      } else if (reply != '\0' || now - stateTime >= RESPONSE_TIMEOUT) {
        Serial.println(reply == '\0' ? "Pi ping timeout" : "Pi ping error");
        stateTime = now;
        state = PI_FAULT;
      }
      break;

    case REQUEST_CLASS:
      sortContent();
      stateTime = now;
      state = WAIT_CLASS;
      break;

    case WAIT_CLASS:
      // Class IDs 0-9; 0 means unknown.
      if (reply >= '0' && reply <= '9') {
        classification = reply - '0';
        Serial.printf("Classification: %d\n", classification);
        stateTime = now;
        state = SIMULATED_SORT;
      } else if (reply != '\0' || now - stateTime >= CLASSIFICATION_TIMEOUT) {
        Serial.println(reply == '\0' ? "Classification timeout" : "Classification error");
        stateTime = now;
        state = PI_FAULT;
      }
      break;

    case SIMULATED_SORT:
      // Simulate the time needed for the mechanical sorting operation.
      if (now - stateTime >= SORT_INTERVAL) {
        state = PING_PI;
      }
      break;

    case PI_FAULT:
      if (now - stateTime >= FAULT_RETRY) {
        state = PING_PI;
      }
      break;
  }
}

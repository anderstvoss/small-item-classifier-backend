#include "ClassifierLink.h"
#include <ArduinoJson.h>
#include <cstdio>
#include <cctype>
#include <cstring>

namespace sic {
namespace {
constexpr uint32_t kHeartbeatTimeoutMs = 3000;
constexpr uint32_t kHandshakeRetryMs = 1000;
constexpr size_t kRxBudgetPerPoll = 256;
bool expired(uint32_t now, uint32_t since, uint32_t span) {
  return static_cast<uint32_t>(now - since) > span;
}
bool integerField(JsonVariantConst value, int32_t& output) {
  if (!value.is<int32_t>()) return false;
  output = value.as<int32_t>();
  return true;
}
}

bool Client::requireClassMap(const char* id) {
  if (!id) return false;
  const size_t n = std::strlen(id);
  if (n != 0 && n != 12) return false;
  for (size_t i = 0; i < n; ++i) {
    if (!std::isxdigit(static_cast<unsigned char>(id[i]))) return false;
  }
  std::strcpy(requiredClassMap_, id);
  if (state_ == State::Ready && n && std::strcmp(requiredClassMap_, classMapId_) != 0)
    fail(Fault::Protocol);
  return true;
}

void Client::publish(EventKind kind, Fault fault, Result result) {
  if (observer_) observer_(context_, Event{kind, fault, result});
}

void Client::fail(Fault reason) {
  resultPending_ = false;
  pendingSeq_ = 0;
  fault_ = reason;
  state_ = State::Fault;
  publish(EventKind::Fault, reason);
}

void Client::reset(uint32_t nowMs) {
  state_ = State::Offline;
  fault_ = Fault::None;
  bootOk_ = false;
  bootId_[0] = '\0';
  classMapId_[0] = '\0';
  used_ = 0;
  discard_ = false;
  resultPending_ = false;
  pendingSeq_ = 0;
  statusSeq_ = 0;
  selfTestSeq_ = 0;
  lastHandshakeMs_ = nowMs;
  publish(EventKind::Offline);
}

void Client::setBootOk(bool high, uint32_t nowMs) {
  if (high == bootOk_) return;
  if (!high) {
    reset(nowMs);
  } else {
    bootOk_ = true;
    state_ = State::Handshake;
    lastHandshakeMs_ = nowMs - kHandshakeRetryMs - 1u;
  }
}

uint32_t Client::nextSequence() {
  if (++sequence_ > 2147483647u || sequence_ == 0) sequence_ = 1;
  return sequence_;
}

bool Client::sendRequest(const char* command, uint32_t sequence) {
  char output[96] = {};
  const int n = std::snprintf(output, sizeof(output),
                              "{\"type\":\"%s\",\"seq\":%lu}\n",
                              command, static_cast<unsigned long>(sequence));
  if (n <= 0 || static_cast<size_t>(n) >= sizeof(output)) return false;
  return uart_.writeBytes(reinterpret_cast<const uint8_t*>(output),
                          static_cast<size_t>(n));
}

bool Client::sendHello(uint32_t nowMs) {
  helloSeq_ = nextSequence();
  lastHandshakeMs_ = nowMs;
  if (!sendRequest("hello", helloSeq_)) {
    fail(Fault::Transport);
    return false;
  }
  state_ = State::Handshake;
  return true;
}

bool Client::requestClassification(uint32_t nowMs, uint32_t timeoutMs) {
  if (state_ != State::Ready || !bootOk_ || timeoutMs == 0 ||
      expired(nowMs, lastHeartbeatMs_, kHeartbeatTimeoutMs)) return false;
  const uint32_t sequence = nextSequence();
  if (!sendRequest("classify", sequence)) {
    fail(Fault::Transport);
    return false;
  }
  pendingSeq_ = sequence;
  resultPending_ = false;
  requestStartMs_ = nowMs;
  requestTimeoutMs_ = timeoutMs;
  state_ = State::WaitingResult;
  return true;
}

bool Client::requestStatus() {
  if (!bootOk_) return false;
  const uint32_t seq = nextSequence();
  if (!sendRequest("status", seq)) { fail(Fault::Transport); return false; }
  statusSeq_ = seq;
  return true;
}

bool Client::requestSelfTest() {
  if (!bootOk_) return false;
  const uint32_t seq = nextSequence();
  if (!sendRequest("self_test", seq)) { fail(Fault::Transport); return false; }
  selfTestSeq_ = seq;
  return true;
}

bool Client::takeResult(Result& out) {
  if (!resultPending_) return false;
  out = result_;
  resultPending_ = false;
  return true;
}

void Client::consume(uint8_t byte, uint32_t nowMs) {
  if (discard_) {
    if (byte == '\n') { discard_ = false; used_ = 0; ++stats_.malformedFrames; }
    return;
  }
  if (byte == '\n') {
    if (used_) {
      buffer_[used_] = '\0';
      parseFrame(nowMs);
      used_ = 0;
    }
  } else if (used_ < kMaxFrameBytes - 1u) {
    buffer_[used_++] = static_cast<char>(byte);
  } else {
    // Reject entire oversize frame, rather than parsing a truncated prefix.
    discard_ = true;
    used_ = 0;
  }
}

void Client::parseFrame(uint32_t nowMs) {
  ++stats_.receivedFrames;
  JsonDocument doc;
  const auto error = deserializeJson(doc, buffer_, used_);
  if (error || !doc.is<JsonObject>()) { ++stats_.malformedFrames; return; }
  JsonObjectConst msg = doc.as<JsonObjectConst>();
  const char* type = msg["type"].as<const char*>();
  int32_t version = -1;
  if (!type || !integerField(msg["v"], version) || version != kProtocolVersion) {
    ++stats_.malformedFrames; return;
  }
  if (std::strcmp(type, "ready") == 0) {
    if (!bootOk_) return;
    const char* id = msg["boot_id"].as<const char*>();
    if (!id || std::strlen(id) < 1 || std::strlen(id) > 24) {
      ++stats_.malformedFrames; return;
    }
    if (msg.containsKey("seq")) {
      int32_t seq = -1;
      if (!integerField(msg["seq"], seq) || static_cast<uint32_t>(seq) != helloSeq_) {
        ++stats_.malformedFrames; return;
      }
    }
    const char* map = msg["class_map_id"].as<const char*>();
    if (map && std::strlen(map) > 12) { ++stats_.malformedFrames; return; }
    if (requiredClassMap_[0] && (!map || std::strcmp(requiredClassMap_, map) != 0)) {
      fail(Fault::Protocol);
      return;
    }
    const bool changed = bootId_[0] && (std::strcmp(id, bootId_) != 0 ||
        std::strcmp(map ? map : "", classMapId_) != 0);
    if (changed) {
      if (pendingSeq_ || resultPending_) ++stats_.rejectedResults;
      resultPending_ = false;
      pendingSeq_ = 0;
    }
    if (map) std::strcpy(classMapId_, map);
    else classMapId_[0] = '\0';
    std::strcpy(bootId_, id);
    lastHeartbeatMs_ = nowMs;
    if (state_ != State::WaitingResult || changed) state_ = State::Ready;
    fault_ = Fault::None;
    publish(EventKind::Ready, changed ? Fault::SessionChanged : Fault::None);
    return;
  }
  if (std::strcmp(type, "initializing") == 0) {
    if (state_ == State::Ready || state_ == State::WaitingResult) fail(Fault::RemoteError);
    return;
  }
  if (std::strcmp(type, "heartbeat") == 0) {
    const char* id = msg["boot_id"].as<const char*>();
    const char* health = msg["state"].as<const char*>();
    const char* map = msg["class_map_id"].as<const char*>();
    if ((requiredClassMap_[0] && !map) ||
        (map && std::strcmp(map, classMapId_) != 0)) return;
    if (!id || !bootId_[0] || std::strcmp(id, bootId_) != 0 ||
        !health || std::strcmp(health, "ready") != 0 ||
        (state_ != State::Ready && state_ != State::WaitingResult)) return;
    lastHeartbeatMs_ = nowMs;
    publish(EventKind::Heartbeat);
    return;
  }
  if (std::strcmp(type, "result") == 0) {
    int32_t seq = -1, id = -1;
    if (!integerField(msg["seq"], seq) || !integerField(msg["class_id"], id) ||
        seq < 0 || id < 0 || id > 65535 || state_ != State::WaitingResult ||
        static_cast<uint32_t>(seq) != pendingSeq_ ||
        !msg["score"].is<float>()) {
      ++stats_.rejectedResults; return;
    }
    const char* map = msg["class_map_id"].as<const char*>();
    if ((requiredClassMap_[0] && !map) ||
        (map && std::strcmp(map, classMapId_) != 0)) {
      ++stats_.rejectedResults; return;
    }
    const char* session = msg["boot_id"].as<const char*>();
    if (session && std::strcmp(session, bootId_) != 0) {
      ++stats_.rejectedResults; return;
    }
    const float score = msg["score"].as<float>();
    if (!(score >= 0.0f && score <= 1.0f)) {
      ++stats_.rejectedResults; return;
    }
    result_ = Result{static_cast<uint32_t>(seq), static_cast<uint16_t>(id), score};
    resultPending_ = true;
    pendingSeq_ = 0;
    state_ = State::Ready;
    ++stats_.completedResults;
    publish(EventKind::Result, Fault::None, result_);
    return;
  }
  if (std::strcmp(type, "status") == 0) {
    int32_t seq = -1;
    if (!integerField(msg["seq"], seq) || statusSeq_ == 0 ||
        static_cast<uint32_t>(seq) != statusSeq_ || !msg["ready"].is<bool>()) {
      ++stats_.malformedFrames; return;
    }
    statusSeq_ = 0;
    Event event;
    event.kind = EventKind::Status;
    event.ok = msg["ready"].as<bool>();
    const char* detail = msg["error"].as<const char*>();
    if (detail) {
      std::strncpy(event.detail, detail, sizeof(event.detail)-1);
    }
    if (observer_) observer_(context_, event);
    return;
  }
  if (std::strcmp(type, "self_test") == 0) {
    int32_t seq = -1, id = -1;
    if (!integerField(msg["seq"], seq) || selfTestSeq_ == 0 ||
        static_cast<uint32_t>(seq) != selfTestSeq_ ||
        !msg["ok"].is<bool>() || !integerField(msg["class_id"], id) ||
        id < 0 || id > 65535) {
      ++stats_.malformedFrames; return;
    }
    selfTestSeq_ = 0;
    Event event;
    event.kind = EventKind::SelfTest;
    event.ok = msg["ok"].as<bool>();
    event.result = Result{static_cast<uint32_t>(seq), static_cast<uint16_t>(id), 0.0f};
    const char* detail = msg["backend"].as<const char*>();
    if (detail) std::strncpy(event.detail, detail, sizeof(event.detail)-1);
    if (observer_) observer_(context_, event);
    return;
  }
  if (std::strcmp(type, "error") == 0) {
    if (msg.containsKey("seq")) {
      int32_t seq = -1;
      if (!integerField(msg["seq"], seq)) return;
      if (static_cast<uint32_t>(seq) == statusSeq_ ||
          static_cast<uint32_t>(seq) == selfTestSeq_) {
        if (static_cast<uint32_t>(seq) == statusSeq_) statusSeq_ = 0;
        if (static_cast<uint32_t>(seq) == selfTestSeq_) selfTestSeq_ = 0;
        Event event;
        event.kind = EventKind::StartupError;
        event.fault = Fault::RemoteError;
        const char* code = msg["code"].as<const char*>();
        if (code) std::strncpy(event.detail, code, sizeof(event.detail)-1);
        if (observer_) observer_(context_, event);
        return;
      }
      if (state_ != State::WaitingResult ||
          static_cast<uint32_t>(seq) != pendingSeq_) return;
      fail(Fault::RemoteError);
    } else {
      const char* code = msg["code"].as<const char*>();
      if (code && (std::strcmp(code, "camera_failure") == 0 ||
                   std::strcmp(code, "initialization_failed") == 0) &&
          (state_ == State::Ready || state_ == State::WaitingResult)) fail(Fault::RemoteError);
      publish(EventKind::StartupError, Fault::RemoteError);
    }
    return;
  }
  // Unrecognized extensions are ignored, not sent to motor-control logic.
}

void Client::poll(uint32_t nowMs) {
  // Expire old requests/liveness before parsing queued replies.
  if (!bootOk_) {
    for (size_t i = 0; i < kRxBudgetPerPoll && uart_.available() > 0; ++i) uart_.readByte();
    return;
  }
  if ((state_ == State::Ready || state_ == State::WaitingResult) &&
      expired(nowMs, lastHeartbeatMs_, kHeartbeatTimeoutMs)) {
    fail(Fault::HeartbeatTimeout);
  } else if (state_ == State::WaitingResult &&
             expired(nowMs, requestStartMs_, requestTimeoutMs_)) {
    fail(Fault::RequestTimeout);
  }
  for (size_t i = 0; i < kRxBudgetPerPoll && uart_.available() > 0; ++i) {
    const int value = uart_.readByte();
    if (value < 0) break;
    consume(static_cast<uint8_t>(value), nowMs);
  }
  if ((state_ == State::Fault || state_ == State::Handshake) &&
      expired(nowMs, lastHandshakeMs_, kHandshakeRetryMs)) {
    sendHello(nowMs);
  }
}
} // namespace sic

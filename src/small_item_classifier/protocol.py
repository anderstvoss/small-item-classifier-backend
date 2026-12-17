"""MCU serial protocol v1: one bounded JSON object per newline."""
import json

PROTOCOL_VERSION = 1
MAX_LINE = 512
REQUEST_TYPES = {"classify", "hello", "ping", "shutdown", "status", "self_test"}


class ProtocolError(ValueError):
    pass


class LineReader:
    """Bounded LF receiver; preserve short reads and discard overflow to LF.

    Serial.read_until can return partial records on timeout. None means no
    complete frame yet; b"" is an oversized record (reported once at LF).
    """
    def __init__(self):
        self.buffer = bytearray()
        self.discard = False

    def read(self, uart) -> bytes | None:
        chunk = uart.read_until(b"\n", size=MAX_LINE)
        if not chunk:
            return None
        complete = chunk.endswith(b"\n")
        if not self.discard and len(self.buffer) + len(chunk) <= MAX_LINE:
            self.buffer.extend(chunk)
        else:
            self.buffer.clear()
            self.discard = True
        if not complete:
            # Exactly MAX_LINE bytes without LF cannot be a valid frame.
            if len(self.buffer) >= MAX_LINE:
                self.buffer.clear()
                self.discard = True
            return None
        line = b"" if self.discard else bytes(self.buffer)
        self.buffer.clear()
        self.discard = False
        return line


def encode(message: dict) -> bytes:
    encoded = (json.dumps(message, separators=(",", ":"), allow_nan=False) + "\n").encode("utf-8")
    if len(encoded) > MAX_LINE:
        raise ProtocolError("message too large")
    return encoded


def decode(line: bytes) -> dict:
    if len(line) > MAX_LINE or not line.endswith(b"\n"):
        raise ProtocolError("invalid line framing or length")
    try:
        msg = json.loads(line)
    except (ValueError, UnicodeDecodeError) as exc:
        raise ProtocolError("invalid JSON") from exc
    if not isinstance(msg, dict) or not isinstance(msg.get("type"), str):
        raise ProtocolError("expected object with string type")
    if msg["type"] in REQUEST_TYPES:
        seq = msg.get("seq")
        if type(seq) is not int or not 0 <= seq <= 2147483647:
            raise ProtocolError("request must contain uint31 seq")
    return msg


def result_message(seq: int, result) -> dict:
    payload = {
        "type": "result", "v": PROTOCOL_VERSION, "seq": seq,
        "class_id": result.class_id, "label": result.label,
        "score": round(result.score, 4), "latency_ms": round(result.latency_ms, 2),
    }
    if "bbox" in result.details:
        payload["bbox"] = result.details["bbox"]
    if result.class_id == 0 and "reason" in result.details:
        payload["reason"] = result.details["reason"]
    return payload

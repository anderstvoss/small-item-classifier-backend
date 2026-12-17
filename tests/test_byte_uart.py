"""Single-byte protocol and simulated Pi peer (no camera or hardware)."""
import pytest
from small_item_classifier.byte_uart import (
    ByteUARTSimulator, class_choices, encode_class, validate_classes
)


class FakeUART:
    def __init__(self):
        self.incoming = b""
        self.outgoing = bytearray()

    def read(self, count):
        chunk, self.incoming = self.incoming[:count], self.incoming[count:]
        return chunk

    def write(self, data):
        self.outgoing.extend(data)
        return len(data)


@pytest.mark.parametrize("value", range(10))
def test_digit_encoding(value):
    assert encode_class(value) == str(value).encode("ascii")


@pytest.mark.parametrize("value", [-1, 10, True, 2.3, "1", None])
def test_unrepresentable_class_rejected(value):
    with pytest.raises(ValueError):
        encode_class(value)


def test_simulator_ping_classify_and_manual_send():
    uart = FakeUART()
    peer = ByteUARTSimulator(uart, class_id=7)
    uart.incoming = b"PCxC"
    assert peer.poll() == b"PCxC"
    assert uart.outgoing == b"K77"
    peer.send_class(0)
    assert uart.outgoing == b"K770"


def test_class_menu_matches_mapping():
    choices = class_choices([{"id": 2, "label": "orange"},
                             {"id": 9, "label": "other"}])
    assert choices == {"0 — UNKNOWN / reject": 0,
                       "2 — orange": 2, "9 — other": 9}
    with pytest.raises(ValueError):
        validate_classes([{"id": 10, "label": "outside wire range"}])

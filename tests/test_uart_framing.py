from collections import deque
from small_item_classifier.protocol import LineReader, MAX_LINE, decode


class FakeUART:
    def __init__(self, *chunks):
        self.chunks = deque(chunks)

    def read_until(self, expected, size):
        assert expected == b"\n" and size == MAX_LINE
        return self.chunks.popleft() if self.chunks else b""


def test_fragmented_frame_survives_timeout():
    reader = LineReader()
    uart = FakeUART(b'{"type":"ping",', b"", b'"seq":7}\n')
    assert reader.read(uart) is None
    assert reader.read(uart) is None
    assert decode(reader.read(uart)) == {"type": "ping", "seq": 7}


def test_oversize_discards_through_lf_and_resyncs():
    reader = LineReader()
    uart = FakeUART(b'x' * MAX_LINE, b'{"type":"ping","seq":9}\n',
                    b'{"type":"ping","seq":10}\n')
    assert reader.read(uart) is None
    assert reader.read(uart) == b""
    assert decode(reader.read(uart))["seq"] == 10


def test_maximum_frame_accepts_fragmented_lf():
    reader = LineReader()
    uart = FakeUART(b'x' * (MAX_LINE - 1), b'\n')
    assert reader.read(uart) is None
    assert len(reader.read(uart)) == MAX_LINE

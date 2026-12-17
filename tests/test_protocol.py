import pytest
from small_item_classifier.protocol import encode, decode, ProtocolError, result_message
from small_item_classifier.types import Result


def test_roundtrip():
    message = {"type": "classify", "seq": 45}
    assert decode(encode(message)) == message


@pytest.mark.parametrize("line", [
    b'{"type":"classify","seq":true}\n',
    b'{"type":"classify","seq":-1}\n',
    b'{"type":"classify"}\n',
    b'{"type":"classify","seq":4}',
    b'not json\n',
    b'x' * 513,
])
def test_malformed_requests(line):
    with pytest.raises(ProtocolError):
        decode(line)


def test_unknown_result():
    msg = result_message(7, Result(0, "UNKNOWN", 0.0))
    assert msg["seq"] == 7 and msg["class_id"] == 0


def test_max_length():
    with pytest.raises(ProtocolError):
        encode({"type": "error", "text": "x" * 1000})

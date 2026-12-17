"""Test both simulator protocols without serial hardware."""
from collections import deque
import json

import pytest

from tools import mcu_sim


class FakeUART:
    def __init__(self, replies):
        self.replies = deque(replies)
        self.sent = []

    def write(self, data):
        self.sent.append(data)

    def read(self, count):
        assert count == 1
        return self.replies.popleft()

    def readline(self):
        return self.replies.popleft()


def test_default_byte_and_explicit_json():
    assert mcu_sim.parse_args(["--port", "test"]).protocol == "byte"
    assert mcu_sim.parse_args(["--port", "test", "--protocol", "json"]).protocol == "json"


def test_byte_round_trip(capsys):
    uart = FakeUART([b"", b"K", b"0", b"K", b"9"])
    mcu_sim.run_byte(uart, 2)
    assert uart.sent == [b"P", b"C", b"P", b"C"]
    assert capsys.readouterr().out.splitlines() == ["Classification: 0", "Classification: 9"]


@pytest.mark.parametrize("reply", [b"E", b"1", b"\n"])
def test_byte_ping_failure_stops_before_classification(reply):
    uart = FakeUART([reply])
    with pytest.raises(RuntimeError):
        mcu_sim.run_byte(uart, 2)
    assert uart.sent == [b"P"]


def test_byte_classification_error_stops_retry():
    uart = FakeUART([b"K", b"E"])
    with pytest.raises(RuntimeError):
        mcu_sim.run_byte(uart, 2)
    assert uart.sent == [b"P", b"C"]


def test_byte_timeout_stops_retry(monkeypatch):
    ticks = iter([0, 0, 4])
    monkeypatch.setattr(mcu_sim.time, "monotonic", lambda: next(ticks))
    uart = FakeUART([b""])
    with pytest.raises(TimeoutError):
        mcu_sim.run_byte(uart, 2)
    assert uart.sent == [b"P"]


def test_json_round_trip():
    uart = FakeUART([b'{"type":"heartbeat"}\n', b'{"type":"result","seq":2,"class_id":1}\n'])
    mcu_sim.run_json(uart, 1)
    assert [json.loads(data) for data in uart.sent] == [
        {"type": "hello", "seq": 1}, {"type": "classify", "seq": 2}
    ]

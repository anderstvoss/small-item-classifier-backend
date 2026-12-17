import json
from http.server import HTTPServer
from threading import Thread
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from small_item_classifier.android_gateway import handler
from small_item_classifier.usb_serial_log import LineBuffer, MAX_LINES, MAX_LINE_BYTES


def test_log_framing_and_bounds():
    buf = LineBuffer()
    buf.feed(b"one\r")
    assert not buf.lines
    buf.feed(b"\ntwo\npartial")
    assert list(buf.lines) == ["one", "two"]
    buf.feed(b"\xff\x1b\n")
    assert list(buf.lines)[-1] == "partial\ufffd\ufffd"
    buf.feed(b"x" * (MAX_LINE_BYTES + 100))
    assert len(buf.pending) == MAX_LINE_BYTES
    buf.feed(b"\n")
    assert buf.lines[-1] == "x" * MAX_LINE_BYTES + " [truncated]"
    for n in range(MAX_LINES + 5):
        buf.feed(f"{n}\n".encode())
    assert len(buf.lines) == MAX_LINES
    assert buf.lines[0] == "5"


def test_log_endpoint_independent_of_classifier_and_authenticated(tmp_path):
    token = "a" * 32
    def logs(count):
        return {"status": "connected", "baud": 115200,
                "lines": ["one", "two"][-count:], "simulated": False}
    server = HTTPServer(("127.0.0.1", 0),
                        handler(tmp_path, token, "127.0.0.1", serial_logs=logs))
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    def get(path, auth=True):
        headers = {"Authorization": "Bearer " + token} if auth else {}
        with urlopen(Request(base + path, headers=headers), timeout=2) as response:
            return json.load(response)
    try:
        assert get("/v1/serial-logs")["lines"] == ["two"]
        assert get("/v1/serial-logs?lines=2")["lines"] == ["one", "two"]
        for path, code, auth in [("/v1/serial-logs?lines=0", 400, True),
                                 ("/v1/serial-logs?lines=101", 400, True),
                                 ("/v1/serial-logs?lines=no", 400, True),
                                 ("/v1/serial-logs", 403, False),
                                 ("/v1/state", 503, True)]:
            with pytest.raises(HTTPError) as exc:
                get(path, auth)
            assert exc.value.code == code
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

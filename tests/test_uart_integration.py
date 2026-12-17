"""Linux integration test: real pyserial framing with synthetic MCU and image replay."""
import json
import os
import pty
import select
import subprocess
import sys
import time

import cv2
import numpy as np
import pytest


def receive(fd, timeout=8, _buffers={}):
    deadline = time.monotonic() + timeout
    data = _buffers.setdefault(fd, bytearray())
    while time.monotonic() < deadline:
        if b"\n" in data:
            line, _, remainder = data.partition(b"\n")
            data[:] = remainder
            return json.loads(line)
        readable, _, _ = select.select([fd], [], [], 0.1)
        if not readable:
            continue
        try:
            data.extend(os.read(fd, 1024))
        except OSError:
            # Slave is not yet opened by classifier process.
            continue
    raise TimeoutError("no UART message")

@pytest.mark.skipif(sys.platform != "linux", reason="PTY test is Linux-only")
def test_uart_request_reply(tmp_path):
    image = np.full((480, 640, 3), 255, np.uint8)
    cv2.ellipse(image, (320, 240), (6, 18), 0, 0, 360, (0, 0, 255), -1)  # tiny red item
    filename = tmp_path / "red.png"
    assert cv2.imwrite(str(filename), image)
    master, slave = pty.openpty()
    path = os.ttyname(slave)
    config = tmp_path / "json.yaml"
    config.write_text("serial:\n  protocol: json\n")
    process = subprocess.Popen(
        [sys.executable, "-m", "small_item_classifier", "--image", str(filename),
         "--port", path, "--config", str(config)], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        env={**os.environ, "SIC_READY_FILE": str(tmp_path / "ready.json")},
    )
    try:
        deadline = time.monotonic() + 10
        while True:
            event = receive(master, max(0.5, deadline - time.monotonic()))
            if event["type"] == "ready":
                assert event["v"] == 1
                break
            if time.monotonic() >= deadline:
                raise TimeoutError("never received READY")
        marker = tmp_path / "ready.json"
        for _ in range(100):
            if marker.exists():
                break
            time.sleep(0.01)
        health = json.loads(marker.read_text())
        assert health["ready"] is True and health["pid"] == process.pid
        assert health["boot_id"] == event["boot_id"]
        os.write(master, b'{"type":"classify",')
        time.sleep(0.3)  # longer than pyserial read timeout
        os.write(master, b'"seq":42}\n')
        for _ in range(12):
            event = receive(master)
            if event.get("type") == "result" and event.get("seq") == 42:
                assert event["class_id"] == 1
                assert event["label"] == "red"
                assert event["elapsed_ms"] >= 0
                break
        else:
            raise AssertionError("missing result for request 42")
    finally:
        process.terminate()
        try:
            process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
        os.close(master)
        os.close(slave)

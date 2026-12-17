"""On Linux, camera failure must not prevent UART diagnostics to an MCU."""
import json
import os
import pty
import select
import subprocess
import sys
import time

import pytest


@pytest.mark.skipif(sys.platform != "linux", reason="Requires POSIX PTY")
def test_missing_camera_retains_serial_control(tmp_path):
    master, slave = pty.openpty()
    camera_file = tmp_path / "missing-camera.jpg"
    config = tmp_path / "json.yaml"
    config.write_text("serial:\n  protocol: json\n")
    process = subprocess.Popen(
        [sys.executable, "-m", "small_item_classifier", "--image", str(camera_file),
         "--port", os.ttyname(slave), "--config", str(config)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    pending = bytearray()

    def receive_until(kind, seq=None, timeout=7.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if b"\n" in pending:
                line, _, remainder = pending.partition(b"\n")
                pending[:] = remainder
                message = json.loads(line)
                if message.get("type") == kind and (seq is None or message.get("seq") == seq):
                    return message
                continue
            ready, _, _ = select.select([master], [], [], 0.1)
            if ready:
                try:
                    pending.extend(os.read(master, 1024))
                except OSError:
                    continue
        raise AssertionError(f"never received {kind} seq={seq}; process={process.poll()}")

    def send(message):
        os.write(master, (json.dumps(message) + "\n").encode())

    try:
        assert receive_until("initializing")["state"] == "camera_starting"
        assert receive_until("error")["code"] == "initialization_failed"
        send({"type": "status", "seq": 5})
        status = receive_until("status", seq=5)
        assert status["ready"] is False
        assert status["error"]
        send({"type": "self_test", "seq": 6})
        self_test = receive_until("self_test", seq=6)
        assert self_test["ok"]
        assert self_test["class_id"] == 1
        send({"type": "classify", "seq": 7})
        result = receive_until("error", seq=7)
        assert result["code"] == "not_ready"
    finally:
        process.terminate()
        try:
            process.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
        os.close(master)
        os.close(slave)

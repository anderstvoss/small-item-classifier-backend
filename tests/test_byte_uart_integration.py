"""End-to-end byte UART tests using a pseudo-terminal and replay camera."""
import os
import pty
import select
import subprocess
import sys
import time

import cv2
import numpy as np
import pytest


def read_byte(master, timeout=5.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        ready, _, _ = select.select([master], [], [], 0.05)
        if ready:
            try:
                data = os.read(master, 1)
            except OSError:  # Pi process has not opened the PTY yet
                continue
            if data:
                return data
    raise TimeoutError("no byte received")


@pytest.mark.skipif(sys.platform != "linux", reason="Requires POSIX PTY")
def test_byte_uart_ping_classify_and_no_json_heartbeat(tmp_path):
    frame = np.full((480, 640, 3), 255, np.uint8)
    cv2.ellipse(frame, (320, 240), (6, 18), 0, 0, 360, (0, 0, 255), -1)
    filename = tmp_path / "red.png"
    assert cv2.imwrite(str(filename), frame)
    settings = tmp_path / "byte.yaml"
    settings.write_text("serial:\n  heartbeat_s: 0.1\n")
    master, slave = pty.openpty()
    ready_marker = tmp_path / "ready.json"
    proc = subprocess.Popen(
        [sys.executable, "-c",
         "import sys; from pathlib import Path; from small_item_classifier import injectable; "
         "injectable.DATA_ROOT = Path(sys.argv.pop(1)); "
         "from small_item_classifier.runtime import main; raise SystemExit(main())",
         str(tmp_path / "datasets"), "--image", str(filename),
         "--config", str(settings), "--port", os.ttyname(slave)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        env={**os.environ, "SIC_READY_FILE": str(ready_marker),
             "SIC_CONTROL_SOCKET": str(tmp_path / "control.sock"),
             "SIC_STATE_FILE": str(tmp_path / "state.json"),
             "SIC_PREVIEW_FILE": str(tmp_path / "preview.jpg")},
    )
    try:
        for _ in range(200):
            if ready_marker.exists():
                break
            if proc.poll() is not None:
                raise AssertionError(proc.stderr.read().decode())
            time.sleep(0.05)
        assert ready_marker.exists(), "Pi never became ready"
        # Heartbeat and initialization messages must not leak JSON/bytes.
        assert not select.select([master], [], [], 0.35)[0]
        os.write(master, b"P")
        assert read_byte(master) == b"K"
        os.write(master, b"C")
        assert read_byte(master) == b"1"
        os.write(master, b"P")
        assert read_byte(master) == b"K"
        assert not select.select([master], [], [], 0.25)[0]
        import json
        from small_item_classifier.operational_control import request_control
        socket_path = str(tmp_path / "control.sock")
        # A real control transaction must accept an explicitly acknowledged
        # four-output profile and preserve the existing one-byte UART contract.
        original = request_control({"type": "get_active"}, socket_path)["profile"]
        from copy import deepcopy
        candidate = deepcopy(original)
        candidate["name"] = "Four-bin bench profile"
        candidate["config"]["classifier"]["classes"] = candidate["config"]["classifier"]["classes"][:4]
        command = {"type": "apply_profile", "profile": candidate}
        assert not request_control(command, socket_path)["ok"]
        assert request_control({"type": "get_active"}, socket_path)["profile"] == original
        command["ack_class_map_change"] = True
        response = request_control(command, socket_path)
        assert response["ok"], response
        assert request_control({"type": "get_active"}, socket_path)["profile"] == candidate
        assert not select.select([master], [], [], 0.25)[0]
        assert request_control({"type": "set_mode", "mode": "developer"}, socket_path)["ok"]
        deadline = time.monotonic() + 5
        first = None
        while time.monotonic() < deadline:
            state = json.loads((tmp_path / "state.json").read_text())
            result = state.get("developer_result") or {}
            if result.get("output") == "1":
                if first is None:
                    first = result["frame_number"]
                elif result["frame_number"] > first:
                    break
            time.sleep(0.05)
        else:
            pytest.fail("no successive developer results")
        assert state["result_number"] == 1
        assert len(state["sort_history"]) == 1
        sort = state["sort_history"][0]
        assert sort["class_id"] == 1 and sort["source"] == "inference"
        assert sort["inference_ms"] >= 0 and sort["response_ms"] >= 0
        assert sort["image_status"] == "ready"
        thumb = cv2.imread(str(tmp_path / "sort-history" / sort["image"]))
        assert thumb is not None and thumb.shape[1] <= 480
        center = thumb[thumb.shape[0] // 2, thumb.shape[1] // 2]
        assert int(center[2]) > int(center[0]) + 50
        assert not select.select([master], [], [], 0.35)[0]
        os.write(master, b"P")
        assert read_byte(master) == b"K"
        os.write(master, b"C")
        assert read_byte(master) == b"E"
        assert request_control({"type": "set_mode", "mode": "automated"}, socket_path)["ok"]
        assert json.loads((tmp_path / "state.json").read_text())["developer_result"] is None
        os.write(master, b"C")
        assert read_byte(master) == b"1"
        capture = {"type": "capture_image", "directory": str(tmp_path / "datasets" / "manual")}
        assert not request_control(capture, socket_path)["ok"]
        assert request_control({"type": "set_mode", "mode": "injectable"}, socket_path)["ok"]
        reply = request_control(capture, socket_path)
        assert reply["ok"], reply
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = json.loads((tmp_path / "state.json").read_text())
            manual = state["injection"]["capture_stats"]["manual"]
            if manual["request_id"] == reply["request_id"] and manual["status"] != "pending":
                break
            time.sleep(0.05)
        else:
            pytest.fail("manual capture never completed")
        assert manual["status"] == "saved", manual
        assert np.array_equal(cv2.imread(manual["path"]), frame)
        assert state["result_number"] == 2
        assert not select.select([master], [], [], 0.25)[0]
        assert request_control({"type": "set_fixed_class", "enabled": True, "class_id": 0}, socket_path)["ok"]
        os.write(master, b"C")
        assert read_byte(master) == b"0"
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            state = json.loads((tmp_path / "state.json").read_text())
            if state["result_number"] == 3:
                break
            time.sleep(0.05)
        assert state["result_number"] == 3
        assert [row["number"] for row in state["sort_history"]] == [3, 2, 1]
        assert state["sort_history"][0]["source"] == "fixed"
        assert state["sort_history"][0]["inference_ms"] is None
        assert not select.select([master], [], [], 0.2)[0]
        assert request_control({"type": "set_fixed_class", "enabled": False}, socket_path)["ok"]
        os.write(master, b"C")
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            pending = json.loads((tmp_path / "state.json").read_text())["injection"]["pending"]
            if pending:
                break
            time.sleep(0.02)
        else:
            pytest.fail("no pending injection")
        os.write(master, b"C")
        assert read_byte(master) == b"E"
        answer = request_control({"type": "submit_class", "request_id": pending["id"],
                                  "class_id": 1}, socket_path)
        assert not answer["ok"]
        assert not select.select([master], [], [], 2.2)[0]
        os.write(master, b"P")
        assert read_byte(master) == b"K"
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        os.close(master)
        os.close(slave)


@pytest.mark.skipif(sys.platform != "linux", reason="Requires POSIX PTY")
def test_byte_uart_unavailable_returns_error(tmp_path):
    settings = tmp_path / "byte.yaml"
    settings.write_text("serial:\n  protocol: byte\n")
    master, slave = pty.openpty()
    proc = subprocess.Popen(
        [sys.executable, "-m", "small_item_classifier",
         "--image", str(tmp_path / "missing.jpg"),
         "--config", str(settings), "--port", os.ttyname(slave)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
    )
    try:
        # Wait for the Pi to open the UART before sending.
        time.sleep(0.5)
        assert proc.poll() is None
        os.write(master, b"P")
        assert read_byte(master) == b"E"
        os.write(master, b"C")
        assert read_byte(master) == b"E"
    finally:
        proc.terminate()
        try:
            proc.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
        os.close(master)
        os.close(slave)

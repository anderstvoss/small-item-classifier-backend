import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import time
import tty

import cv2
import numpy as np
import pytest

from small_item_classifier.camera import FollowImageCamera


def test_reload_atomic_image(tmp_path):
    path = tmp_path / "camera.png"
    a = np.zeros((480, 640, 3), np.uint8)
    assert cv2.imwrite(str(path), a)
    camera = FollowImageCamera(path)
    assert not camera.capture().any()
    a[:] = (0, 255, 0)
    next_path = tmp_path / "next.png"
    assert cv2.imwrite(str(next_path), a)
    next_path.replace(path)
    assert np.all(camera.capture() == a)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux PTY simulator")
def test_live_stream_and_simulated_uart(tmp_path):
    root = Path(__file__).resolve().parents[1]
    profile = root / "configs/capture-replay/localized_hsv-generous.json"
    path = tmp_path / "camera.png"
    frame = np.zeros((480, 640, 3), np.uint8)
    assert cv2.imwrite(str(path), frame)
    master, slave = pty.openpty()
    tty.setraw(slave)
    state_path = tmp_path / "state.json"
    env = {**os.environ, "SIC_STATE_FILE": str(state_path),
           "SIC_PREVIEW_FILE": str(tmp_path/"preview.jpg"),
           "SIC_CONTROL_SOCKET": str(tmp_path/"control.sock"),
           "SIC_READY_FILE": str(tmp_path/"ready.json")}
    proc = subprocess.Popen([sys.executable, "-m", "small_item_classifier.runtime",
                             "--profile", str(profile), "--image", str(path), "--follow-image",
                             "--port", os.ttyname(slave)], env=env)
    def wait_for(predicate):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            try:
                state = json.loads(state_path.read_text())
                if predicate(state):
                    return state
            except (OSError, ValueError):
                pass
            time.sleep(.05)
        pytest.fail("simulator state not reached")

    def command(request, reply):
        os.write(master, request)
        assert select.select([master], [], [], 5)[0]
        assert os.read(master, 1) == reply

    try:
        wait_for(lambda s: s.get("ready"))
        from small_item_classifier.operational_control import request_control
        sock = str(tmp_path/"control.sock")
        assert request_control({"type":"classification_stream_lease"}, sock)["ok"]
        state = wait_for(lambda s: (s.get("classification_preview") or {}).get("class_id") == 0)
        assert state["result_number"] == 0 and state["last_sort_reply"] is None
        assert not select.select([master], [], [], .25)[0]
        command(b"P", b"K")
        command(b"C", b"0")
        wait_for(lambda s: (s.get("last_sort_reply") or {}).get("output") == "0")
        yellow = tuple(int(v) for v in cv2.cvtColor(np.array([[[26,170,250]]],np.uint8),cv2.COLOR_HSV2BGR)[0,0])
        cv2.circle(frame, (390,190), 35, yellow, -1)
        next_path = tmp_path/"next.png"
        assert cv2.imwrite(str(next_path), frame)
        next_path.replace(path)
        state = wait_for(lambda s: (s.get("classification_preview") or {}).get("class_id") == 3)
        assert state["last_sort_reply"]["output"] == "0"
        assert state["classification_preview"]["details"]["bbox"]
        assert (tmp_path/"classification-preview.jpg").is_file()
        command(b"C", b"3")
        wait_for(lambda s: (s.get("last_sort_reply") or {}).get("output") == "3")
        assert not select.select([master], [], [], .25)[0]
        assert request_control({"type":"set_mode","mode":"developer"}, sock)["ok"]
        command(b"C", b"E")
        wait_for(lambda s: (s.get("last_sort_reply") or {}).get("output") == "E")
        assert request_control({"type":"set_mode","mode":"injectable"}, sock)["ok"]
        assert request_control({"type":"enqueue_classes","classes":[2]}, sock)["ok"]
        command(b"C", b"2")
        wait_for(lambda s: (s.get("last_sort_reply") or {}).get("output") == "2")
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        os.close(master)
        os.close(slave)

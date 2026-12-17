"""Exercise C++ simulated MCU UART against the real Python classifier over PTY."""
import os
import pty
import subprocess
import sys

import cv2
import numpy as np


def test_pi_classifier_to_cpp_peer(tmp_path):
    peer = os.environ.get("SIC_MCU_PEER")
    if not peer:
        raise RuntimeError("SIC_MCU_PEER must point to the compiled native MCU peer")
    image = np.full((480, 640, 3), 255, dtype=np.uint8)
    # BGR red object inside default localized search region.
    image[220:260, 300:340] = (0, 0, 255)
    filename = tmp_path / "red.png"
    assert cv2.imwrite(str(filename), image)

    # ClassifierLink is a JSON/LF peer; do not inherit the Pi's byte default.
    config = tmp_path / "json.yaml"
    config.write_text("serial:\n  protocol: json\n", encoding="utf-8")
    master_fd, slave_fd = pty.openpty()
    # Pi uses slave; native MCU peer inherits master.
    pi = subprocess.Popen(
        [sys.executable, "-m", "small_item_classifier", "--image", str(filename),
         "--port", os.ttyname(slave_fd), "--config", str(config)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        peer_run = subprocess.run([peer, str(master_fd)], pass_fds=(master_fd,),
                                  capture_output=True, text=True, timeout=12)
        assert peer_run.returncode == 0, (
            f"native peer status={peer_run.returncode}\n"
            f"stdout: {peer_run.stdout}\nstderr: {peer_run.stderr}"
        )
        assert "PASS: real Pi Python replay" in peer_run.stdout
    finally:
        pi.terminate()
        try:
            pi.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            pi.kill()
            pi.communicate()
        os.close(master_fd)
        os.close(slave_fd)

#!/usr/bin/env python3
"""Launch the production operator GUI and runtime with replay hardware.

Linux desktop audit only; no real serial port, camera, SPI or Pi service.
Run: .venv-desktop/bin/python launch-audit.py
"""
import argparse
import os
import pty
import select
import subprocess
import sys
import tempfile
import time
import tty
from pathlib import Path

import cv2
import numpy as np


def stop(process):
    if process is None or process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", type=Path, help="Replay a local 640x480 image instead of the synthetic red object")
    args = parser.parse_args()
    work = Path(tempfile.mkdtemp(prefix="sic-audit-"))
    image = args.image.resolve() if args.image else work / "sample.png"
    if args.image:
        frame = cv2.imread(str(image))
        if frame is None or frame.shape != (480, 640, 3):
            parser.error("--image must be a readable 640x480 image for the default profile")
    else:
        frame = np.full((480, 640, 3), 150, dtype=np.uint8)
        cv2.circle(frame, (320, 240), 15, (0, 0, 255), -1)
        if not cv2.imwrite(str(image), frame):
            raise OSError("could not write synthetic image")

    env = os.environ.copy()
    for key in ("NOTIFY_SOCKET", "WATCHDOG_PID", "WATCHDOG_USEC"):
        env.pop(key, None)
    env.update({
        "SIC_PREVIEW_FILE": str(work / "preview.jpg"),
        "SIC_STATE_FILE": str(work / "state.json"),
        "SIC_CONTROL_SOCKET": str(work / "control.sock"),
        "SIC_READY_FILE": str(work / "ready.json"),
        "SIC_INJECTION_TIMEOUT_S": "30",
        "SIC_PREVIEW_FPS": "15",
    })
    print(f"Audit directory (retained): {work}", flush=True)
    master, slave = pty.openpty()
    runtime = gui = None
    try:
        tty.setraw(slave)
        runtime = subprocess.Popen([
            sys.executable, "-m", "small_item_classifier",
            "--image", str(image), "--port", os.ttyname(slave),
        ], env=env)
        deadline = time.monotonic() + 15
        while not (work / "ready.json").exists():
            if runtime.poll() is not None:
                raise RuntimeError(f"classifier exited during startup ({runtime.returncode})")
            if time.monotonic() >= deadline:
                raise RuntimeError("classifier did not become ready within 15 seconds")
            time.sleep(0.05)

        gui = subprocess.Popen([
            sys.executable, "-m", "small_item_classifier.operator_gui",
            "--snapshot", env["SIC_PREVIEW_FILE"],
            "--state", env["SIC_STATE_FILE"],
            "--control", env["SIC_CONTROL_SOCKET"],
        ], env=env)
        print("P = ping, C = classify, Q = quit", flush=True)
        print("Command: ", end="", flush=True)
        pending = False
        deadline = 0.0
        # Poll child processes even while waiting for terminal input or a reply.
        while runtime.poll() is None and gui.poll() is None:
            readers = [master] if pending else [sys.stdin]
            readable, _, _ = select.select(readers, [], [], 0.1)
            if pending:
                if master in readable:
                    print("Response:", os.read(master, 1), flush=True)
                    pending = False
                    print("Command: ", end="", flush=True)
                elif time.monotonic() >= deadline:
                    # A late byte could be mistaken for the next request.
                    raise RuntimeError("response timed out; restart audit to clear serial state")
                continue
            if sys.stdin not in readable:
                continue
            line = sys.stdin.readline()
            if not line:
                break
            command = line.strip().upper()
            if command == "Q":
                break
            if command not in ("P", "C"):
                print("Command: ", end="", flush=True)
                continue
            os.write(master, command.encode("ascii"))
            pending = True
            deadline = time.monotonic() + 35
        if runtime.poll() not in (None, 0):
            raise RuntimeError(f"classifier exited ({runtime.returncode})")
        if gui.poll() not in (None, 0):
            raise RuntimeError(f"operator GUI exited ({gui.returncode})")
        return 0
    except KeyboardInterrupt:
        return 0
    except (OSError, RuntimeError) as exc:
        print(f"Audit failed: {exc}", file=sys.stderr)
        return 1
    finally:
        stop(gui)
        stop(runtime)
        os.close(master)
        os.close(slave)


if __name__ == "__main__":
    raise SystemExit(main())

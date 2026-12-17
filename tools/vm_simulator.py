"""Linux-only VM test bench: real classifier service, image feed and PTY MCU peer."""
import argparse
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile
import time
import tkinter as tk
from tkinter import filedialog, ttk

import cv2
import numpy as np


def replace_image(source, target, size):
    bgr = cv2.imread(str(source))
    if bgr is None:
        raise ValueError(f"Cannot decode {source}")
    if (bgr.shape[1], bgr.shape[0]) != tuple(size):
        raise ValueError(f"Expected {tuple(size)}, got {bgr.shape[1]}x{bgr.shape[0]}")
    write_frame(bgr, target)


def write_frame(bgr, target):
    temp = target.with_name("next.png")
    if not cv2.imwrite(str(temp), bgr):
        raise OSError("Cannot encode simulated frame")
    os.replace(temp, target)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", type=Path, default=Path("configs/capture-replay/localized_hsv-generous.json"))
    parser.add_argument("--image", type=Path)
    parser.add_argument("--session-parent", type=Path, default=Path.home()/".local/share/sic-vm-simulator",
                        help="Keep session logs and captures here")
    args = parser.parse_args(argv)
    if not sys.platform.startswith("linux"):
        parser.error("requires Linux PTY")
    import pty
    import tty
    from small_item_classifier.config import load_config
    from small_item_classifier.operational_profile import import_profile, load_document
    cfg, _, _ = import_profile(load_document(args.profile), load_config())
    if cfg["serial"]["protocol"] != "byte":
        parser.error("simulator requires a byte UART profile")
    size = cfg["camera"]["width"], cfg["camera"]["height"]
    root = tk.Tk()
    root.title("Classifier VM — camera and ESP32 simulator")
    root.geometry("620x440")
    args.session_parent.mkdir(parents=True, exist_ok=True)
    # Short socket path even if user selects a long session storage path.
    with tempfile.TemporaryDirectory(prefix="sic-vm-") as tmp:
        directory = Path(tmp)
        frame = directory/"camera.png"
        if args.image:
            replace_image(args.image, frame, size)
        else:
            write_frame(np.zeros((size[1], size[0], 3), dtype=np.uint8), frame)
        master, slave = pty.openpty()
        tty.setraw(slave)
        os.set_blocking(master, False)
        children = []
        try:
            env = {k:v for k,v in os.environ.items() if not k.startswith("SIC_") and k not in ("NOTIFY_SOCKET", "WATCHDOG_USEC", "WATCHDOG_PID")}
            env.update(SIC_STATE_FILE=str(directory/"state.json"),
                       SIC_CONTROL_SOCKET=str(directory/"control.sock"),
                       SIC_PREVIEW_FILE=str(directory/"preview.jpg"),
                       SIC_READY_FILE=str(directory/"ready.json"),
                       SIC_INJECTION_TIMEOUT_S="30")
            cfg_path = directory/"config.json"
            cfg_path.write_text(json.dumps(cfg))
            service = subprocess.Popen([sys.executable, "-m", "small_item_classifier.runtime",
                "--profile", str(args.profile.resolve()), "--image", str(frame),
                "--follow-image", "--port", os.ttyname(slave)], env=env)
            children.append(service)
            image_label = tk.StringVar(value=args.image.name if args.image else "Blank frame")
            status = tk.StringVar(value="Starting simulated Pi service")
            ttk.Label(root, text="Simulated camera image", font=("TkDefaultFont", 12, "bold")).pack(anchor="w", padx=12, pady=8)
            ttk.Label(root, textvariable=image_label, width=65).pack(anchor="w", padx=12)
            log = tk.Text(root, height=12, width=65, state="disabled")
            session_log = []
            def append(message):
                line = time.strftime("%H:%M:%S") + "  " + message
                session_log.append(line)
                log.configure(state="normal")
                log.insert("end", line + "\n")
                log.see("end")
                log.configure(state="disabled")
            def choose():
                name = filedialog.askopenfilename(parent=root, filetypes=[("Images", "*.png *.jpg *.jpeg *.bmp *.webp")])
                if name:
                    try:
                        replace_image(Path(name), frame, size)
                        image_label.set(Path(name).name)
                        append("Camera updated: " + Path(name).name)
                    except (OSError, ValueError) as exc:
                        status.set(str(exc))
            ttk.Button(root, text="Select camera image…", command=choose).pack(anchor="w", padx=12, pady=5)
            row = ttk.Frame(root)
            row.pack(fill="x", padx=12)
            pending = None
            def send(command):
                nonlocal pending
                if pending is not None or not (directory/"ready.json").exists():
                    return
                try:
                    os.write(master, command)
                    pending = command
                    append(f"ESP32 → Pi: {command.decode()}")
                    status.set("Waiting for reply (injectable mode may require input)")
                except OSError as exc:
                    status.set(str(exc))
            p_button = ttk.Button(row, text="P — Ping", command=lambda: send(b"P"))
            c_button = ttk.Button(row, text="C — Classify", command=lambda: send(b"C"))
            p_button.pack(side="left")
            c_button.pack(side="left", padx=8)
            ttk.Label(root, textvariable=status, width=75).pack(anchor="w", padx=12, pady=8)
            log.pack(fill="both", expand=True, padx=12, pady=8)
            operator = None
            def open_operator():
                nonlocal operator
                if operator is not None and operator.poll() is None:
                    return
                operator = subprocess.Popen([sys.executable, "-m", "small_item_classifier.operator_gui",
                    "--config", str(cfg_path), "--snapshot", str(directory/"preview.jpg"),
                    "--state", str(directory/"state.json"), "--control", str(directory/"control.sock")], env=env)
                children.append(operator)
            ttk.Button(row, text="Open operator GUI", command=open_operator).pack(side="left", padx=8)
            opened = False
            def poll():
                nonlocal pending, opened
                ready = service.poll() is None and (directory/"ready.json").exists()
                if ready and not opened:
                    open_operator()
                    opened = True
                    status.set("Ready — normal operator GUI connected")
                if select.select([master], [], [], 0)[0]:
                    try:
                        data = os.read(master, 64)
                    except (OSError, BlockingIOError):
                        data = b""
                    for value in data:
                        append("Pi → ESP32: " + repr(chr(value)))
                        pending = None
                        status.set("Reply received")
                if service.poll() is not None:
                    status.set("Classifier service exited; inspect terminal")
                for button in (p_button, c_button):
                    button.configure(state="normal" if ready and pending is None else "disabled")
                root.after(50, poll)
            root.after(50, poll)
            root.mainloop()
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.terminate()
            for child in children:
                try:
                    child.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
            os.close(master)
            os.close(slave)
            # Preserve data outside the ephemeral socket directory.
            import shutil
            saved = Path(tempfile.mkdtemp(prefix="session-", dir=args.session_parent))
            if (directory/"datasets").is_dir():
                shutil.copytree(directory/"datasets", saved/"datasets")
            if "session_log" in locals():
                (saved/"uart.log").write_text("\n".join(session_log)+"\n")
            print(f"Simulator session saved to {saved}")


if __name__ == "__main__":
    main()

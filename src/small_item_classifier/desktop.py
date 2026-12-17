"""Desktop test bench: live camera preview, classification and HSV calibration.

Launch with small-item-desktop. All inference calls are routed through the
existing headless runtime factory and classify_frame dispatcher.
"""
import argparse
import csv
from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
from queue import Empty, Full, Queue
import threading
import time

import cv2
import yaml

from .config import load_config
from .byte_uart import ByteUARTSimulator, class_choices
from .color_profile import (config_from_profile, destination,
                            region_mask, validate_profile)
from .desktop_core import DesktopProcessor, SourceSpec, is_network_stream, open_source
from .operational_control import DEFAULT_PREVIEW, DEFAULT_STATE, request_control
from .operational_profile import export_profile, import_profile, load_document
from .wsl_support import diagnostic_lines, is_wsl


class CaptureWorker:
    """Camera I/O and potentially expensive inference never block Tk's UI loop."""

    def __init__(self, spec, config, live=True, rate_hz=20):
        self.spec = spec
        self.config = deepcopy(config)
        self.live = live
        self.rate_hz = float(rate_hz)
        self.commands = Queue()
        self.frames = Queue(maxsize=1)
        self.events = Queue()
        self.stop_signal = threading.Event()
        self.thread = threading.Thread(target=self._run, name="desktop-capture", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_signal.set()
        self.thread.join(timeout=0.4)
        return not self.thread.is_alive()

    def _publish_frame(self, rgb):
        try:
            self.frames.put_nowait(rgb)
        except Full:
            try:
                self.frames.get_nowait()
            except Empty:
                pass
            try:
                self.frames.put_nowait(rgb)
            except Full:
                pass

    def _run(self):
        source = None
        try:
            source = (open_source(self.spec, self.config["camera"])
                      if self.spec.kind in ("picamera", "configured") else open_source(self.spec))
            processor = None if self.spec.kind == "snapshot" and not self.live else DesktopProcessor(self.config)
            self.events.put(("status", "Camera/source ready"))
            pending = 0
            count = 0
            previous_result_time = None
            waiting = False
            while not self.stop_signal.is_set():
                started = time.perf_counter()
                try:
                    while True:
                        command, value = self.commands.get_nowait()
                        if command == "live":
                            self.live = bool(value)
                        elif command == "once":
                            pending += 1
                        elif command == "configure":
                            try:
                                if processor is not None:
                                    processor.reconfigure(value)
                                self.config = deepcopy(value)
                                self.events.put(("status", "Configuration applied"))
                            except Exception as exc:
                                self.events.put(("error", f"Configuration rejected: {exc}"))
                except Empty:
                    pass

                rgb = source.read_rgb()
                if rgb is None:
                    if self.spec.kind != "snapshot":
                        self.events.put(("status", "End of video / camera disconnected"))
                        break
                    if not waiting:
                        self.events.put(("source_waiting", "Waiting for fresh operational camera frame"))
                        waiting = True
                    self.stop_signal.wait(0.5)
                    continue
                if waiting:
                    self.events.put(("status", "Operational snapshot source ready"))
                    waiting = False
                revision = getattr(source, "frame_revision", None)
                if revision is None or revision != getattr(self, "_last_revision", None):
                    self._publish_frame(rgb)
                    self._last_revision = revision
                    age_ms = getattr(source, "age_ms", None)
                    if age_ms is not None:
                        self.events.put(("frame_age", round(age_ms)))
                count += 1

                if self.live or pending:
                    if processor is None:
                        processor = DesktopProcessor(self.config)
                    if pending:
                        pending -= 1
                    try:
                        result = processor.classify(rgb)
                    except Exception as exc:
                        self.live = False  # fail closed, not 20 repeated errors/sec
                        pending = 0
                        self.events.put(("error", f"Inference stopped: {exc}"))
                    else:
                        now = time.perf_counter()
                        actual_hz = (1.0 / (now - previous_result_time)
                                     if previous_result_time is not None and
                                     now > previous_result_time else 0.0)
                        previous_result_time = now
                        self.events.put(("result", (count, datetime.now(timezone.utc),
                                                    result, rgb.copy(), actual_hz)))

                delay = max(0.0, 1.0 / max(1.0, self.rate_hz) -
                            (time.perf_counter() - started))
                self.stop_signal.wait(delay)
        except Exception as exc:
            self.events.put(("error", f"Capture failed: {type(exc).__name__}: {exc}"))
        finally:
            if source is not None:
                source.close()
            self.events.put(("stopped", "Capture stopped"))


def parse_roi(raw: str):
    if raw.strip().lower() in ("", "none", "full"):
        return None
    entries = [v.strip() for v in raw.split(",")]
    if len(entries) != 4:
        raise ValueError("ROI must be x,y,width,height or 'full'")
    roi = [int(v) for v in entries]
    if min(roi[:2]) < 0 or min(roi[2:]) <= 0:
        raise ValueError("ROI coordinates must be >=0 and dimensions >0")
    return roi


class DesktopApp:
    """Tkinter controller. Pillow renders frames without OpenCV HighGUI."""

    FIELDS = (
        ("min_saturation", "Min saturation (0–255)", int),
        ("min_value", "Min brightness (0–255)", int),
        ("min_area", "Min object area (px)", int),
        ("max_area_fraction", "Max region area fraction", float),
        ("min_concentration", "Min hue concentration", float),
        ("max_hue_distance", "Max hue distance (0–90)", float),
        ("min_dominance_ratio", "Object dominance ratio", float),
        ("open_kernel", "Opening kernel (odd)", int),
        ("close_kernel", "Closing kernel (odd)", int),
        ("min_pixels", "Min pixels (global HSV)", int),
    )

    def __init__(self, root, config, config_path=None, physical_lighting=False):
        import tkinter as tk
        from tkinter import filedialog, messagebox, simpledialog, ttk
        from tkinter.scrolledtext import ScrolledText
        from PIL import Image, ImageTk

        self.tk, self.ttk = tk, ttk
        self.filedialog, self.messagebox, self.simpledialog = (
            filedialog, messagebox, simpledialog)
        self.Image, self.ImageTk = Image, ImageTk
        self.root = root
        self.root.title("Small Item Classifier — Live Sorting Monitor")
        self.root.geometry("1280x850")
        self.root.minsize(1000, 690)
        self.config = deepcopy(config)
        self.config_path = config_path
        self.class_rows = deepcopy(self.config["classifier"]["classes"])
        self.sort_profile = None
        self.profile_workspace = None
        self.training_workspace = None
        self.physical_lighting = physical_lighting
        self.pi_uart = None
        self.pi_peer = None
        self.pi_class_choices = {}
        self.physical_ring = None
        self.worker = None
        self.latest_rgb = None
        self.classified_rgb = None
        self.latest_result = None
        self.overlay_until = 0.0
        self.preview_geometry = None
        self.drag_start = None
        self.csv_handle = None
        self.csv_writer = None
        self.photo = None
        self.status = tk.StringVar(value="Waiting for robot camera")
        self.profile_name = tk.StringVar(value="Machine config")
        self.draft_status = tk.StringVar(value="Draft matches loaded profile")
        self.active_status = tk.StringVar(value="Robot profile: connecting…")
        self.profile_dirty = False
        self._draft_revision = 0
        self._pending_apply_revision = None
        self._populating = False
        self.operational = False
        self._status_path = Path(DEFAULT_STATE)
        self._last_state_check = 0.0
        self._last_operational_result = None
        self.control_events = Queue()

        self.prediction = tk.StringVar(value="No classification yet")
        self.pi_uart_port = tk.StringVar(value=self.config["serial"]["port"])
        self.pi_choice = tk.StringVar()
        self.pi_test_status = tk.StringVar(value="Disconnected")
        self.metrics = tk.StringVar(value="Score: —    Latency: —    Rate: —")
        self.source_index = tk.StringVar(value="0")
        self.live = tk.BooleanVar(value=True)
        self.rate = tk.StringVar(value="20")
        self.backend = tk.StringVar()
        self.model = tk.StringVar()
        self.roi = tk.StringVar()
        self.vars = {key: tk.StringVar() for key, _, _ in self.FIELDS}

        style = ttk.Style()
        if "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("Prediction.TLabel", font=("TkDefaultFont", 18, "bold"))
        style.configure("Status.TLabel", font=("TkDefaultFont", 10))

        toolbar = ttk.Frame(root, padding=10)
        toolbar.pack(fill="x")
        ttk.Label(toolbar, text="Webcam index:").pack(side="left")
        ttk.Entry(toolbar, textvariable=self.source_index, width=5).pack(side="left", padx=4)
        ttk.Button(toolbar, text="Start webcam", command=self.start_webcam).pack(
            side="left", padx=3)
        ttk.Button(toolbar, text="Configured camera", command=lambda: self.start_source(
            SourceSpec("configured"))).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Pi CSI", command=lambda: self.start_source(
            SourceSpec("picamera"))).pack(side="left", padx=3)
        ttk.Button(toolbar, text="Open image", command=self.open_image).pack(
            side="left", padx=3)
        ttk.Button(toolbar, text="Open video", command=self.open_video).pack(
            side="left", padx=3)
        ttk.Button(toolbar, text="Open stream", command=self.open_stream).pack(
            side="left", padx=3)
        ttk.Button(toolbar, text="Stop", command=self.stop_source).pack(
            side="left", padx=3)
        ttk.Label(toolbar, text="Max FPS:").pack(side="left", padx=(15, 2))
        ttk.Entry(toolbar, textvariable=self.rate, width=5).pack(side="left")
        ttk.Label(toolbar, textvariable=self.status, style="Status.TLabel").pack(
            side="right")
        if is_wsl():
            ttk.Label(root, text=(
                "WSL2: Windows webcams are not automatically Linux camera devices. "
                "Use image/video, Open stream, or a verified /dev/videoN; "
                "run small-item-desktop --diagnose for setup help."),
                padding=(10, 0), wraplength=1000).pack(fill="x")

        main = ttk.Panedwindow(root, orient="horizontal")
        main.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        left = ttk.Frame(main)
        right = ttk.Frame(main, width=355)
        main.add(left, weight=4)
        main.add(right, weight=2)

        self.canvas = tk.Canvas(left, bg="#17202b", height=510, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.create_text(350, 240, text="Open a camera, video or image",
                                fill="#ffffff")
        self.canvas.bind("<ButtonPress-1>", self.roi_begin)
        self.canvas.bind("<B1-Motion>", self.roi_motion)
        self.canvas.bind("<ButtonRelease-1>", self.roi_end)
        self.canvas.bind("<Configure>", self.redraw)

        actions = ttk.Frame(left, padding=(0, 8))
        actions.pack(fill="x")
        ttk.Checkbutton(actions, text="Test local inference (extra CPU)", variable=self.live,
                        command=self.change_live).pack(side="left", padx=(0, 12))
        ttk.Button(actions, text="Classify once", command=self.once).pack(side="left", padx=3)
        ttk.Button(actions, text="Save frame", command=self.save_frame).pack(
            side="left", padx=3)
        ttk.Button(actions, text="Save labeled sample", command=self.save_sample).pack(
            side="left", padx=3)
        ttk.Button(actions, text="Edit production profile…", command=self.open_color_editor).pack(
            side="left", padx=9)

        ttk.Label(left, textvariable=self.prediction, style="Prediction.TLabel").pack(
            anchor="w", pady=(2, 2))
        ttk.Label(left, textvariable=self.metrics).pack(anchor="w")
        ttk.Label(left, text="Recent classifications").pack(anchor="w", pady=(8, 2))
        self.history = ttk.Treeview(left, columns=("time", "id", "label", "score", "ms"),
                                     show="headings", height=5)
        for col, width in (("time", 95), ("id", 42), ("label", 90),
                           ("score", 65), ("ms", 65)):
            self.history.heading(col, text=col.upper())
            self.history.column(col, width=width, stretch=True)
        self.history.pack(fill="x")
        ttk.Label(left, text="Detection details / rejection diagnostics").pack(
            anchor="w", pady=(8, 2))
        self.details = ScrolledText(left, height=5, state="disabled", font=("Courier", 10))
        self.details.pack(fill="x")

        notebook = ttk.Notebook(right)
        notebook.pack(fill="both", expand=True)
        tuning = ttk.Frame(notebook, padding=12)
        classes = ttk.Frame(notebook, padding=12)
        uart_test = ttk.Frame(notebook, padding=12)
        production = ttk.Frame(notebook, padding=12)
        lighting = ttk.Frame(notebook, padding=12)
        training = ttk.Frame(notebook, padding=12)
        profiles = ttk.Frame(notebook, padding=12)
        notebook.add(profiles, text="Profiles / live apply")
        notebook.add(tuning, text="Detection")
        notebook.add(classes, text="Classes / output")
        notebook.add(uart_test, text="Pi UART test")
        notebook.add(production, text="Profile studio")
        notebook.add(lighting, text="Lighting")
        notebook.add(training, text="Training data")

        ttk.Label(profiles, text="Profile name").pack(anchor="w")
        ttk.Entry(profiles, textvariable=self.profile_name).pack(fill="x", pady=(2, 8))
        ttk.Label(profiles, textvariable=self.draft_status, wraplength=310).pack(
            anchor="w", pady=(4, 10))
        ttk.Button(profiles, text="Import JSON profile…",
                   command=self.import_json_profile).pack(fill="x", pady=3)
        ttk.Button(profiles, text="Update draft from edited settings",
                   command=self.apply).pack(fill="x", pady=3)
        ttk.Button(profiles, text="Apply draft to running robot",
                   command=self.apply_to_robot).pack(fill="x", pady=(18, 3))
        ttk.Label(profiles, textvariable=self.active_status,
                  wraplength=315).pack(fill="x", pady=(4, 10))
        ttk.Button(profiles, text="Reload active robot profile",
                   command=self.reload_robot_profile).pack(fill="x", pady=3)
        ttk.Button(profiles, text="Export draft profile…",
                   command=self.export_json_profile).pack(fill="x", pady=(20, 3))
        ttk.Label(profiles, text=(
            "Edits remain in memory until Apply draft to running robot. "
            "Export writes a standalone JSON profile; live apply is temporary. "
            "Camera/UART changes require a service restart. "
            "The ESP32 must use matching class IDs and routing."),
            wraplength=310, justify="left").pack(anchor="w", pady=(16, 0))

        ttk.Label(tuning, text="Backend").pack(anchor="w")
        ttk.Combobox(tuning, textvariable=self.backend, state="readonly",
                     values=("localized_hsv", "hsv", "onnx", "classical")).pack(fill="x", pady=(2, 8))
        ttk.Label(tuning, text="ONNX model path (optional)").pack(anchor="w")
        model_row = ttk.Frame(tuning)
        model_row.pack(fill="x", pady=(2, 8))
        ttk.Entry(model_row, textvariable=self.model).pack(side="left", fill="x", expand=True)
        ttk.Button(model_row, text="…", width=3, command=self.choose_model).pack(
            side="left")

        ttk.Label(tuning, text="Search ROI: x,y,width,height").pack(anchor="w")
        roi_row = ttk.Frame(tuning)
        roi_row.pack(fill="x", pady=(2, 8))
        ttk.Entry(roi_row, textvariable=self.roi).pack(side="left", fill="x", expand=True)
        ttk.Button(roi_row, text="Full", command=self.full_roi).pack(side="left")
        ttk.Label(tuning, text="Or drag on the video to select a search region.").pack(
            anchor="w", pady=(0, 10))

        for key, label, _ in self.FIELDS:
            row = ttk.Frame(tuning)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, width=9, textvariable=self.vars[key]).pack(side="right")

        ttk.Button(tuning, text="Apply settings", command=self.apply).pack(
            fill="x", pady=(14, 3))
        ttk.Button(tuning, text="Load YAML…", command=self.load_yaml).pack(
            fill="x", pady=3)
        ttk.Button(tuning, text="Save YAML…", command=self.save_yaml).pack(
            fill="x", pady=3)
        ttk.Label(tuning, text="Advanced settings remain editable in YAML.\n"
                  "Pi exposure and gain require Pi camera hardware.",
                  justify="left", wraplength=315).pack(anchor="w", pady=(12, 0))

        ttk.Label(classes, text="Hue reference classes (OpenCV hue 0–179)").pack(anchor="w")
        self.class_table = ttk.Treeview(classes, columns=("id", "label", "hue"),
                                        show="headings", height=12)
        for col, width in (("id", 42), ("label", 125), ("hue", 60)):
            self.class_table.heading(col, text=col.upper())
            self.class_table.column(col, width=width)
        self.class_table.pack(fill="x", pady=(6, 8))
        btns = ttk.Frame(classes)
        btns.pack(fill="x")
        ttk.Button(btns, text="Add", command=self.add_class).pack(side="left", padx=2)
        ttk.Button(btns, text="Edit selected", command=self.edit_class).pack(
            side="left", padx=2)
        ttk.Button(btns, text="Remove", command=self.remove_class).pack(
            side="left", padx=2)
        ttk.Button(classes, text="Apply class mapping", command=self.apply).pack(
            fill="x", pady=(12, 8))
        ttk.Separator(classes).pack(fill="x", pady=12)
        ttk.Label(classes, text="Testing and capture").pack(anchor="w", pady=(0, 8))
        self.record_btn = ttk.Button(classes, text="Record classification CSV…",
                                      command=self.toggle_csv)
        self.record_btn.pack(fill="x", pady=3)
        ttk.Label(classes, text="Includes UTC timestamp, frame index, label, class ID,\n"
                  "score, inference latency and raw diagnostic JSON.",
                  justify="left", wraplength=315).pack(anchor="w", pady=(8, 0))
        ttk.Label(classes, text="Score is a heuristic quality metric for HSV;\n"
                  "not a calibrated probability.", justify="left",
                  wraplength=315).pack(anchor="w", pady=(20, 0))

        ttk.Label(uart_test, text="Single-byte Pi simulator (P/K, C/0–9)").pack(
            anchor="w", pady=(0, 12))
        ttk.Label(uart_test, text="Port (115200 8N1)").pack(anchor="w")
        ttk.Entry(uart_test, textvariable=self.pi_uart_port).pack(
            fill="x", pady=(3, 8))
        self.pi_connect_btn = ttk.Button(uart_test, text="Connect",
                                          command=self.toggle_pi_uart)
        self.pi_connect_btn.pack(fill="x", pady=4)
        ttk.Label(uart_test, text="Simulated class sent on C").pack(
            anchor="w", pady=(15, 3))
        self.pi_class_menu = ttk.Combobox(uart_test, textvariable=self.pi_choice,
                                           state="readonly")
        self.pi_class_menu.pack(fill="x")
        ttk.Button(uart_test, text="Send selected class now",
                   command=self.send_pi_class).pack(fill="x", pady=(10, 4))
        ttk.Label(uart_test, textvariable=self.pi_test_status,
                  wraplength=300).pack(anchor="w", pady=(10, 10))
        ttk.Label(uart_test, text=(
            "Uses IDs from Classes / output (or loaded color profile). "
            "Edit the class mapping there, then select the category here. "
            "Class 0 means unknown/reject. "
            "Stop the headless small-item-classifier service before connecting "
            "to its UART. This is a simulated result, not camera inference. "
            "Only send manually while the ESP32 expects a classification."),
            wraplength=305, justify="left").pack(anchor="w")

        from .profile_workspace import ProfileWorkspace
        self.profile_workspace = ProfileWorkspace(
            self, production, lighting, physical_lighting=physical_lighting)
        from .training_workspace import TrainingWorkspace
        self.training_workspace = TrainingWorkspace(self, training)
        self.populate_config()
        tracked = [self.backend, self.model, self.roi, self.profile_name, *self.vars.values()]
        for variable in tracked:
            variable.trace_add("write", self.mark_draft_dirty)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(40, self.poll)

    def populate_config(self):
        self._populating = True
        c = self.config["classifier"]
        self.backend.set(c["backend"])
        self.model.set(c.get("model") or "")
        self.roi.set("full" if self.config.get("roi") is None
                     else ",".join(map(str, self.config["roi"])))
        for key, _, _ in self.FIELDS:
            self.vars[key].set(str(c.get(key, "")))
        self.class_rows = deepcopy(c["classes"])
        self.populate_classes()
        self._populating = False

    def populate_classes(self):
        self.pi_class_choices = class_choices(self.class_rows)
        if hasattr(self, "pi_class_menu"):
            options = list(self.pi_class_choices)
            self.pi_class_menu.configure(values=options)
            if self.pi_choice.get() not in self.pi_class_choices:
                self.pi_choice.set(options[0])
        self.class_table.delete(*self.class_table.get_children())
        for i, entry in enumerate(self.class_rows):
            self.class_table.insert("", "end", iid=str(i),
                                    values=(entry["id"], entry["label"],
                                            entry.get("hue", "—")))

    def mark_draft_dirty(self, *_):
        if not self._populating:
            self.profile_dirty = True
            self._draft_revision += 1
            self.draft_status.set("Unsaved in-memory changes — robot unchanged")

    def import_json_profile(self):
        path = self.filedialog.askopenfilename(
            filetypes=[("JSON profiles", "*.json"), ("All files", "*.*")])
        if not path:
            return
        try:
            cfg, routing, name = import_profile(load_document(path), self.config)
            if cfg["classifier"]["backend"] != "remote_vlm":
                DesktopProcessor(cfg)
            self.config, self.sort_profile = cfg, routing
            self.profile_name.set(name)
            self.populate_config()
            self.mark_draft_dirty()
            if self.worker and self.worker.thread.is_alive():
                self.worker.commands.put(("configure", deepcopy(cfg)))
            self.status.set(f"Imported {Path(path).name} to draft; robot unchanged")
        except Exception as exc:
            self.messagebox.showerror("Import profile failed", str(exc))

    def export_json_profile(self):
        if not self.apply():
            return
        try:
            document = export_profile(self.config, self.sort_profile,
                                      self.profile_name.get())
            path = self.filedialog.asksaveasfilename(
                defaultextension=".json",
                filetypes=[("JSON profiles", "*.json")])
            if path:
                Path(path).write_text(json.dumps(document, indent=2) + "\n",
                                      encoding="utf-8")
                self.status.set(f"Exported draft: {Path(path).name} (robot unchanged)")
        except Exception as exc:
            self.messagebox.showerror("Export profile failed", str(exc))

    def _send_control(self, message, kind):
        def send():
            try:
                result = request_control(message)
            except Exception as exc:
                result = {"ok": False, "error": str(exc)}
            self.control_events.put((kind, result))
        threading.Thread(target=send, name="profile-control", daemon=True).start()

    def apply_to_robot(self):
        if not self.operational:
            self.active_status.set("Open the operational camera monitor first")
            return
        if not self.apply():
            return
        try:
            document = export_profile(self.config, self.sort_profile,
                                      self.profile_name.get())
            self._pending_apply_revision = self._draft_revision
            self._send_control({"type": "apply_profile", "profile": document}, "apply")
            self.active_status.set("Validating profile on robot…")
        except Exception as exc:
            self.messagebox.showerror("Cannot apply profile", str(exc))

    def reload_robot_profile(self):
        if not self.operational:
            self.active_status.set("Open the operational monitor first")
            return
        if self.profile_dirty and not self.messagebox.askyesno(
                "Discard draft?", "Replace current in-memory draft with the active robot profile?"):
            return
        self._send_control({"type": "get_active"}, "reload")

    def _read_operational_state(self):
        if not self.operational or time.monotonic() - self._last_state_check < 0.16:
            return
        self._last_state_check = time.monotonic()
        try:
            if time.time() - self._status_path.stat().st_mtime > 3:
                raise OSError("stale state")
            state = json.loads(self._status_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.active_status.set("Robot service offline or status unavailable")
            return
        self.active_status.set(
            f"Robot: {state.get('profile_name', 'unknown')} | "
            f"{'ready' if state.get('ready') else 'not ready'} | "
            f"{state.get('backend', 'unknown')}")
        result = state.get("last_result")
        if result is not None:
            identity = (state.get("boot_id"), result.get("number"))
            if identity != self._last_operational_result and self.latest_rgb is not None:
                from types import SimpleNamespace
                self._last_operational_result = identity
                item = SimpleNamespace(
                    class_id=result["class_id"], label=result["label"],
                    score=result["score"], latency_ms=result["latency_ms"],
                    details=result.get("details", {}))
                self.show_result(
                    result["number"],
                    datetime.fromtimestamp(result["timestamp"], timezone.utc),
                    item, self.latest_rgb.copy(), 0.0)
                if result.get("bin_id") is not None and self.sort_profile is None:
                    self.prediction.set(self.prediction.get() +
                                        f" → bin {result['bin_id']}")
                self.metrics.set(self.metrics.get().replace("Classifications: 0.0/s",
                                                            "Robot result"))
        if not state.get("ready"):
            self.status.set(f"Robot not ready: {state.get('error', '')}")

    def collect_config(self):
        cfg = deepcopy(self.config)
        c = cfg["classifier"]
        c["backend"] = self.backend.get()
        c["model"] = self.model.get().strip() or None
        cfg["roi"] = parse_roi(self.roi.get())
        # Drawing a legacy rectangular ROI supersedes any profile shape.
        if cfg["roi"] is not None:
            c.pop("region", None)
        for key, _, kind in self.FIELDS:
            raw = self.vars[key].get().strip()
            if raw:
                c[key] = kind(raw)
        c["classes"] = deepcopy(self.class_rows)
        ids = [row["id"] for row in c["classes"]]
        if not ids or len(set(ids)) != len(ids) or min(ids) <= 0:
            raise ValueError("class IDs must be unique and > 0")
        if c["backend"] in ("localized_hsv", "hsv") and any(
                "hue" not in row for row in c["classes"]):
            raise ValueError("HSV requires hue values for every class")
        if not (0 <= c["min_saturation"] <= 255 and 0 <= c["min_value"] <= 255):
            raise ValueError("HSV saturation/value thresholds must be 0–255")
        return cfg

    def apply(self):
        try:
            cfg = self.collect_config()
            if cfg["classifier"]["backend"] != "remote_vlm":
                DesktopProcessor(cfg)  # desktop inference forbidden for remote_vlm
        except Exception as exc:
            self.messagebox.showerror("Invalid configuration", str(exc))
            return False
        if self.sort_profile is not None:
            # Keep routing synchronized when users use the existing threshold
            # and class controls, and default new classes to reject.
            from .color_profile import THRESHOLD_FIELDS
            updated = deepcopy(self.sort_profile)
            updated["colors"] = deepcopy(cfg["classifier"]["classes"])
            updated["thresholds"] = {
                key: cfg["classifier"][key] for key in THRESHOLD_FIELDS
            }
            updated["routes"] = {
                str(c["id"]): updated["routes"].get(str(c["id"]), updated["reject_bin"])
                for c in updated["colors"]
            }
            if cfg["roi"] is not None:
                updated["region"] = {
                    "shape": "rectangle",
                    "bounds": deepcopy(cfg["roi"]),
                    "margin_px": 0,
                    "reference_size": (
                        [self.latest_rgb.shape[1], self.latest_rgb.shape[0]]
                        if self.latest_rgb is not None else
                        [cfg["camera"]["width"], cfg["camera"]["height"]]
                    ),
                }
            try:
                updated = validate_profile(updated)
                cfg = config_from_profile(updated, cfg)
            except (ValueError, TypeError) as exc:
                self.messagebox.showerror("Invalid color sorting profile", str(exc))
                return False
            self.sort_profile = updated
            if self.profile_workspace is not None:
                self.profile_workspace.set_active(updated)
            self.roi.set("full")
        self.config = cfg
        if self.worker and self.worker.thread.is_alive():
            self.worker.commands.put(("configure", deepcopy(cfg)))
        self.mark_draft_dirty()
        self.status.set("Draft updated — robot unchanged until live apply")
        self.redraw()
        return True

    def current_frame(self):
        """Return only a frame from an active source; never test stale capture."""
        if (self.worker is None or not self.worker.thread.is_alive()
                or self.worker.stop_signal.is_set()):
            return None
        return self.latest_rgb

    def open_color_editor(self):
        # The staged workspace is authoritative for production profile editing.
        self.profile_workspace.edit()

    def accept_color_profile(self, profile, config):
        # Do not disturb a working classifier until all validation passes.
        profile = validate_profile(profile)
        config = config_from_profile(profile, config)
        DesktopProcessor(config)
        # Do not leave the old physical color active under a new recipe.
        if self.physical_ring is not None:
            self.release_physical_rgb()
        self.sort_profile = deepcopy(profile)
        self.config = deepcopy(config)
        self.populate_config()
        if self.profile_workspace is not None:
            self.profile_workspace.set_active(profile)
        if self.worker and self.worker.thread.is_alive():
            self.worker.commands.put(("configure", deepcopy(config)))
        self.profile_name.set(profile["name"])
        self.mark_draft_dirty()
        self.status.set("Color, crop and lighting draft updated — robot unchanged")
        self.redraw()

    def apply_physical_rgb(self):
        # Explicit operator action only; ordinary desktop replay never opens SPI.
        if (Path(DEFAULT_PREVIEW).parent / "control.sock").exists():
            self.messagebox.showerror("Lighting busy", "Running sorter owns illumination; apply its profile instead")
            return
        from .lighting import WS2812Ring
        try:
            cfg = self.config["lighting"]
            if not cfg["enabled"]:
                self.release_physical_rgb()
                self.status.set("Lighting disabled in profile")
                return
            if self.physical_ring is None:
                self.physical_ring = WS2812Ring(cfg["pixel_count"])
            self.physical_ring.set_rgb(cfg["rgb"])
            self.status.set(f"Physical LEDs: {cfg['rgb']}")
        except Exception as exc:
            self.release_physical_rgb()
            self.messagebox.showerror("Physical lighting", str(exc))

    def release_physical_rgb(self):
        ring, self.physical_ring = self.physical_ring, None
        if ring is not None:
            try:
                ring.close()
                self.status.set("Physical LEDs off; SPI released")
            except Exception as exc:
                self.messagebox.showerror("Physical lighting shutdown", str(exc))

    def choose_model(self):
        path = self.filedialog.askopenfilename(filetypes=[("Model file", "*.onnx *.json"),
                                                          ("All files", "*.*")])
        if path:
            self.model.set(path)

    def full_roi(self):
        self.roi.set("full")
        self.apply()

    def load_yaml(self):
        path = self.filedialog.askopenfilename(filetypes=[("YAML", "*.yaml *.yml")])
        if not path:
            return
        try:
            config = load_config(path)
            if config["classifier"]["backend"] != "remote_vlm":
                DesktopProcessor(config)
        except Exception as exc:
            self.messagebox.showerror("Cannot load configuration", str(exc))
            return
        self.config, self.config_path = config, path
        self.sort_profile = None  # YAML does not contain a bin routing table.
        self.profile_name.set(Path(path).stem)
        self.populate_config()
        if self.worker and self.worker.thread.is_alive():
            self.worker.commands.put(("configure", deepcopy(config)))
        self.mark_draft_dirty()
        self.status.set(f"Loaded {Path(path).name} as draft; robot unchanged")

    def save_yaml(self):
        try:
            cfg = self.collect_config()
            if cfg["classifier"]["backend"] != "remote_vlm":
                DesktopProcessor(cfg)
        except Exception as exc:
            self.messagebox.showerror("Invalid configuration", str(exc))
            return
        path = self.filedialog.asksaveasfilename(
            defaultextension=".yaml", initialfile="desktop-calibration.yaml",
            filetypes=[("YAML", "*.yaml *.yml")])
        if path:
            Path(path).write_text(yaml.safe_dump(cfg, sort_keys=False),
                                  encoding="utf-8")
            self.config, self.config_path = cfg, path
            self.status.set(f"Saved {Path(path).name}")

    def start_webcam(self):
        try:
            cam = self.config["camera"]
            spec = SourceSpec("webcam", self.source_index.get().strip(),
                              int(cam["width"]), int(cam["height"]))
            self.start_source(spec)
        except Exception as exc:
            self.messagebox.showerror("Camera selection", str(exc))

    def open_image(self):
        path = self.filedialog.askopenfilename(filetypes=[
            ("Images", "*.png *.jpg *.jpeg *.bmp *.tif *.tiff"), ("All", "*.*")])
        if path:
            self.live.set(False)
            self.start_source(SourceSpec("image", path))

    def open_video(self):
        path = self.filedialog.askopenfilename(filetypes=[
            ("Video", "*.mp4 *.mkv *.avi *.mov *.webm"), ("All", "*.*")])
        if path:
            self.start_source(SourceSpec("video", path))

    def open_stream(self):
        value = self.simpledialog.askstring(
            "Open network stream", "HTTP(S) or RTSP video stream URL:")
        if not value:
            return
        try:
            if not is_network_stream(value.strip()):
                raise ValueError("Expected a valid HTTP(S)/RTSP stream URL")
            self.start_source(SourceSpec("video", value.strip()))
        except (OSError, ValueError) as exc:
            self.messagebox.showerror("Invalid stream URL", str(exc))

    def start_source(self, spec):
        try:
            hz = float(self.rate.get())
            if not 1 <= hz <= 120:
                raise ValueError("Max FPS must be in [1,120]")
            cfg = self.collect_config()
            if not (spec.kind == "snapshot" and not self.live.get()):
                DesktopProcessor(cfg)
            if spec.kind in ("picamera", "configured", "webcam") and (
                    Path(DEFAULT_PREVIEW).parent / "control.sock").exists():
                raise RuntimeError("Robot service already owns camera; stop the sorter before direct camera testing")
            if self.worker and not self.worker.stop():
                raise RuntimeError("Previous capture has not stopped; try Stop again")
            self.config = cfg
            self.operational = spec.kind == "snapshot"
            if self.operational:
                self._status_path = Path(spec.value).with_name("operational-state.json")
                self._last_operational_result = None
            self.worker = CaptureWorker(spec, cfg, live=self.live.get(), rate_hz=hz)
            self.latest_rgb = self.classified_rgb = self.latest_result = None
            self.overlay_until = 0.0
            self.prediction.set("No classification yet")
            self.worker.start()
            if self.operational and not self.profile_dirty:
                self._send_control({"type": "get_active"}, "startup")
            # Do not expose credentials or query tokens from a stream URL in the UI.
            source_name = ("network stream" if spec.kind == "video" and
                           is_network_stream(spec.value) else spec.value)
            self.status.set(f"Opening {spec.kind}: {source_name}")
        except Exception as exc:
            self.messagebox.showerror("Cannot start source", str(exc))

    def stop_source(self):
        self.release_physical_rgb()
        if self.worker:
            stopped = self.worker.stop()
            self.status.set("Stopped" if stopped else "Stopping capture…")

    def change_live(self):
        if self.worker:
            self.worker.commands.put(("live", self.live.get()))

    def once(self):
        if self.worker and self.worker.thread.is_alive():
            self.worker.commands.put(("once", None))
        else:
            self.status.set("Open a source first")

    def edit_class(self):
        selected = self.class_table.selection()
        if not selected:
            return
        idx = int(selected[0])
        old = self.class_rows[idx]
        label = self.simpledialog.askstring("Edit class", "Label:", initialvalue=old["label"])
        if label is None:
            return
        label = label.strip()
        if not label:
            self.messagebox.showerror("Class", "Label cannot be empty")
            return
        ident = self.simpledialog.askinteger("Edit class", "Class ID (>0):",
                                              initialvalue=old["id"], minvalue=1)
        if ident is None:
            return
        hue = self.simpledialog.askfloat("Edit class", "Hue (0–179):",
                                         initialvalue=old.get("hue", 0), minvalue=0,
                                         maxvalue=179.999)
        if hue is None:
            return
        edited = deepcopy(old)
        edited.update(id=ident, label=label, hue=hue)
        self.class_rows[idx] = edited
        self.populate_classes()
        self.mark_draft_dirty()

    def add_class(self):
        next_id = max([r["id"] for r in self.class_rows], default=0) + 1
        self.class_rows.append({"id": next_id, "label": f"class_{next_id}", "hue": 0})
        self.populate_classes()
        self.mark_draft_dirty()

    def remove_class(self):
        selected = self.class_table.selection()
        if selected:
            self.class_rows.pop(int(selected[0]))
            self.populate_classes()
            self.mark_draft_dirty()

    def selected_pi_class(self):
        return self.pi_class_choices[self.pi_choice.get()]

    def toggle_pi_uart(self):
        if self.pi_uart is not None:
            self.disconnect_pi_uart()
            return
        if (Path(DEFAULT_PREVIEW).parent / "control.sock").exists():
            self.messagebox.showerror("UART busy", "Running sorter owns UART; stop it before bench simulation")
            return
        try:
            if self.training_workspace.active and not self.training_workspace.motors_disabled.get():
                raise ValueError("Confirm ESP32 motor outputs disabled in Training data tab")
            import serial
            port = self.pi_uart_port.get().strip()
            if not port:
                raise ValueError("Specify a serial port")
            options = {"port": port, "baudrate": 115200,
                       "timeout": 0, "write_timeout": 0.2}
            if os.name == "posix":
                options["exclusive"] = True
            uart = serial.Serial(**options)
            try:
                peer = ByteUARTSimulator(uart, self.selected_pi_class())
            except Exception:
                uart.close()
                raise
            self.pi_uart, self.pi_peer = uart, peer
            self.pi_connect_btn.configure(text="Disconnect")
            self.pi_test_status.set(f"Connected to {port}; waiting for P or C")
        except Exception as exc:
            self.messagebox.showerror("Pi UART test", str(exc))

    def disconnect_pi_uart(self):
        if self.pi_uart is not None:
            try:
                self.pi_uart.close()
            finally:
                self.pi_uart = self.pi_peer = None
        self.pi_connect_btn.configure(text="Connect")
        self.pi_test_status.set("Disconnected")

    def send_pi_class(self):
        if self.training_workspace.active:
            self.pi_test_status.set("Manual nonzero UART outputs disabled during training")
            return
        if self.pi_peer is None:
            self.pi_test_status.set("Connect the serial port first")
            return
        try:
            category = self.selected_pi_class()
            self.pi_peer.send_class(category)
            self.pi_test_status.set(f"Sent class {category} manually")
        except Exception as exc:
            self.pi_test_status.set(f"UART write failed: {exc}")
            self.disconnect_pi_uart()

    def poll(self):
        while True:
            try:
                kind, response = self.control_events.get_nowait()
            except Empty:
                break
            if not response.get("ok"):
                self.active_status.set(
                    f"{kind.title()} failed: {response.get('error', 'unknown error')}")
            elif kind == "apply":
                if self._draft_revision == self._pending_apply_revision:
                    self.profile_dirty = False
                    self.draft_status.set("Draft applied to robot (not saved on disk)")
                else:
                    self.draft_status.set("Robot applied earlier draft; newer edits remain in memory")
                self.active_status.set(
                    f"Active: {response.get('profile_name')} | "
                    f"map {response.get('class_map_id')}")
            else:
                if kind == "reload" or not self.profile_dirty:
                    try:
                        cfg, routing, name = import_profile(response["profile"], self.config)
                        self.config, self.sort_profile = cfg, routing
                        self.profile_name.set(name)
                        self.populate_config()
                        if self.worker and self.worker.thread.is_alive():
                            self.worker.commands.put(("configure", deepcopy(cfg)))
                        self.profile_dirty = False
                        self.draft_status.set("Draft matches active robot profile")
                    except Exception as exc:
                        self.active_status.set(f"Cannot read robot profile: {exc}")
        self._read_operational_state()
        fresh_frame = False
        if self.pi_peer is not None:
            try:
                collecting = self.training_workspace.active
                # A human label is never sent as a motor-actuating result.
                self.pi_peer.class_id = 0 if collecting else self.selected_pi_class()
                received = self.pi_peer.poll()
                if b"C" in received:
                    if collecting:
                        self.training_workspace.on_uart_request()
                        self.pi_test_status.set("Collection C: replied reject/0; awaiting user label and capture")
                    else:
                        self.pi_test_status.set(
                            f"Received C; replied class {self.pi_peer.class_id}")
                elif b"P" in received:
                    self.pi_test_status.set("Received P; replied K")
            except Exception as exc:
                self.disconnect_pi_uart()
                self.pi_test_status.set(f"UART disconnected: {exc}")
        if self.worker:
            try:
                while True:
                    self.latest_rgb = self.worker.frames.get_nowait()
                    fresh_frame = True
            except Empty:
                pass
            for _ in range(120):
                try:
                    kind, payload = self.worker.events.get_nowait()
                except Empty:
                    break
                if kind == "result":
                    self.show_result(*payload)
                elif kind == "error":
                    self.status.set(payload)
                    self.live.set(False)
                elif kind == "source_waiting":
                    self.latest_rgb = self.classified_rgb = self.latest_result = None
                    self.preview_geometry = None
                    self.overlay_until = 0.0
                    self.photo = None
                    self.canvas.delete("all")
                    self.prediction.set("No fresh frame")
                    self.metrics.set("Score: —    Latency: —    Rate: —")
                    self.status.set(payload)
                elif kind == "status":
                    self.status.set(payload)
                elif kind == "frame_age" and self.operational:
                    self.status.set(f"Live robot camera • frame age {payload} ms")
                elif kind == "stopped" and self.worker.stop_signal.is_set():
                    self.status.set(payload)
        if self.latest_rgb is not None and fresh_frame:
            self.redraw()
        self.root.after(40, self.poll)

    def show_result(self, index, timestamp, result, frame, hz):
        self.latest_result, self.classified_rgb = result, frame
        self.overlay_until = time.monotonic() + 1.5
        text = f"{result.label.upper()}   (class {result.class_id})"
        if result.class_id == 0:
            text = "UNKNOWN / REJECTED"
        bin_row = (destination(self.sort_profile, result.class_id)
                   if self.sort_profile is not None else None)
        if bin_row is not None:
            text += f"  →  {bin_row['name']} (bin {bin_row['id']})"
        self.prediction.set(text)
        self.metrics.set(f"Score: {result.score:.3f}   "
                         f"Inference: {result.latency_ms:.2f} ms   "
                         f"Classifications: {hz:.1f}/s")
        self.details.configure(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", json.dumps(result.details, indent=2))
        self.details.configure(state="disabled")
        self.history.insert("", 0, values=(
            timestamp.astimezone().strftime("%H:%M:%S"), result.class_id,
            result.label, f"{result.score:.3f}", f"{result.latency_ms:.2f}"))
        while len(self.history.get_children()) > 80:
            self.history.delete(self.history.get_children()[-1])
        if self.csv_writer is not None:
            self.csv_writer.writerow([
                timestamp.isoformat(), index, result.class_id, result.label,
                result.score, round(result.latency_ms, 3),
                result.details.get("reason", ""), json.dumps(result.details),
                bin_row["id"] if bin_row is not None else "",
                bin_row["name"] if bin_row is not None else ""])
            self.csv_handle.flush()

    def redraw(self, _event=None):
        if self.latest_rgb is None:
            return
        # Always draw detection bounds on the same frame that produced them.
        # In manual mode show the result briefly, then resume the live preview.
        show_overlay = (
            not self.operational and self.classified_rgb is not None
            and self.latest_result is not None
            and (self.live.get() or time.monotonic() < self.overlay_until))
        frame = self.classified_rgb if show_overlay else self.latest_rgb
        h, w = frame.shape[:2]
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 10 or ch < 10:
            return
        scale = min(cw / w, ch / h)
        dw, dh = max(1, round(w * scale)), max(1, round(h * scale))
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        resized = self.Image.fromarray(frame).resize((dw, dh),
                                                       self.Image.Resampling.BILINEAR)
        self.photo = self.ImageTk.PhotoImage(resized)
        self.canvas.delete("all")
        self.canvas.create_image(ox, oy, image=self.photo, anchor="nw")
        self.preview_geometry = (ox, oy, scale, w, h)
        try:
            roi = parse_roi(self.roi.get())
        except ValueError:
            roi = None
        if self.sort_profile is not None:
            # Preview the exact expanded crop mask used by the classifier.
            try:
                bounds, mask = region_mask(
                    self.sort_profile["region"], w, h)
                ox2, oy2 = bounds[:2]
                contours, _ = cv2.findContours(
                    mask.astype("uint8"), cv2.RETR_EXTERNAL,
                    cv2.CHAIN_APPROX_SIMPLE)
                for contour in contours:
                    points = cv2.approxPolyDP(contour, 1.2, True)[:, 0, :]
                    if len(points) < 2:
                        continue
                    coords = [p for x, y in points for p in (
                        ox + (int(x) + ox2) * scale,
                        oy + (int(y) + oy2) * scale)]
                    self.canvas.create_line(*coords, *coords[:2],
                                            fill="#facc15", width=2)
            except ValueError:
                self.status.set("Profile crop does not match camera image dimensions")
        elif roi is not None:
            self._rectangle(roi, "#facc15", "Search ROI")
        details = self.latest_result.details if show_overlay else {}
        if "bbox" in details:
            self._rectangle(details["bbox"], "#34d399", "Detected object")

    def _rectangle(self, bounds, color, title):
        if not self.preview_geometry:
            return
        ox, oy, s, _, _ = self.preview_geometry
        x, y, w, h = bounds
        x0, y0 = ox + x * s, oy + y * s
        self.canvas.create_rectangle(x0, y0, x0 + w * s, y0 + h * s,
                                      outline=color, width=2)
        self.canvas.create_text(x0 + 4, y0 + 4, text=title, fill=color,
                                anchor="nw", font=("TkDefaultFont", 10, "bold"))

    def pixel_point(self, event):
        if not self.preview_geometry:
            return None
        ox, oy, scale, width, height = self.preview_geometry
        x = round((event.x - ox) / scale)
        y = round((event.y - oy) / scale)
        return max(0, min(width - 1, x)), max(0, min(height - 1, y))

    def roi_begin(self, event):
        self.drag_start = self.pixel_point(event)

    def roi_motion(self, event):
        if not self.drag_start or not self.preview_geometry:
            return
        second = self.pixel_point(event)
        x0, y0 = self.drag_start
        x1, y1 = second
        self.canvas.delete("roi-draft")
        ox, oy, scale, _, _ = self.preview_geometry
        self.canvas.create_rectangle(ox + x0 * scale, oy + y0 * scale,
                                     ox + x1 * scale, oy + y1 * scale,
                                     outline="#facc15", dash=(4, 3), width=2,
                                     tags="roi-draft")

    def roi_end(self, event):
        if self.drag_start is None:
            return
        second = self.pixel_point(event)
        first = self.drag_start
        self.drag_start = None
        if second is None:
            return
        x0, x1 = sorted((first[0], second[0]))
        y0, y1 = sorted((first[1], second[1]))
        if x1 - x0 < 3 or y1 - y0 < 3:
            return
        self.roi.set(f"{x0},{y0},{x1-x0},{y1-y0}")
        self.apply()

    def save_frame(self):
        frame = (self.latest_rgb if self.operational else
                 (self.classified_rgb if self.classified_rgb is not None else self.latest_rgb))
        if frame is None:
            self.status.set("No frame available")
            return
        path = self.filedialog.asksaveasfilename(defaultextension=".png",
                                                 filetypes=[("PNG", "*.png")])
        if path:
            if not cv2.imwrite(path, cv2.cvtColor(frame, cv2.COLOR_RGB2BGR)):
                self.messagebox.showerror("Save failed", path)
            else:
                self.status.set(f"Saved frame {Path(path).name}")

    def save_sample(self):
        if self.operational:
            self.status.set("Robot predictions are not ground-truth labels; use human-guided training capture")
            return
        if self.classified_rgb is None or self.latest_result is None:
            self.status.set("Classify a frame before saving a labeled sample")
            return
        root = self.filedialog.askdirectory(title="Choose dataset root directory")
        if not root:
            return
        # Never trust a backend-provided label as an arbitrary filesystem path.
        label = "".join(ch if ch.isalnum() or ch in "-_" else "_"
                        for ch in self.latest_result.label) or "UNKNOWN"
        folder = Path(root) / label
        folder.mkdir(parents=True, exist_ok=True)
        filename = folder / f"sample-{datetime.now(timezone.utc):%Y%m%dT%H%M%S%fZ}.png"
        if not cv2.imwrite(str(filename),
                           cv2.cvtColor(self.classified_rgb, cv2.COLOR_RGB2BGR)):
            self.messagebox.showerror("Save failed", str(filename))
        else:
            self.status.set(f"Saved {filename}")

    def toggle_csv(self):
        if self.csv_handle is not None:
            self.csv_handle.close()
            self.csv_handle = self.csv_writer = None
            self.record_btn.configure(text="Record classification CSV…")
            self.status.set("CSV recording stopped")
            return
        path = self.filedialog.asksaveasfilename(
            defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if path:
            self.csv_handle = open(path, "w", newline="", encoding="utf-8")
            self.csv_writer = csv.writer(self.csv_handle)
            self.csv_writer.writerow(["timestamp_utc", "frame", "class_id", "label",
                                      "score", "latency_ms", "reason", "details_json",
                                      "bin_id", "bin_name"])
            self.csv_handle.flush()
            self.record_btn.configure(text="Stop CSV recording")
            self.status.set(f"Recording {Path(path).name}")

    def close(self):
        if self.training_workspace is not None and self.training_workspace.active:
            self.training_workspace.toggle()
        self.disconnect_pi_uart()
        self.release_physical_rgb()
        if self.worker:
            self.worker.stop()
        if self.csv_handle is not None:
            self.csv_handle.close()
        self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="Existing Pi-compatible YAML configuration")
    parser.add_argument("--profile", help="JSON color sorting profile (overrides HSV/ROI YAML fields)")
    parser.add_argument("--image", help="Open still image at startup")
    parser.add_argument("--video", help="Open video file or HTTP(S)/RTSP stream")
    parser.add_argument("--camera", help="Start webcam index at startup (e.g., 0)")
    parser.add_argument("--snapshot", help="Watch atomic JPEGs from the operational classifier")
    parser.add_argument("--pi-camera", action="store_true", help="Open native Picamera2 CSI camera (no MCU)")
    parser.add_argument("--diagnose", action="store_true",
                        help="Print WSLg, Tk and V4L2 diagnostics without opening the GUI")
    parser.add_argument("--configured-camera", action="store_true", help="Open machine YAML camera without MCU")
    parser.add_argument("--physical-lighting", action="store_true", help="Opt in to manual SPI LED controls; stop runtime first")
    args = parser.parse_args(argv)
    if args.physical_lighting and args.snapshot:
        parser.error("--physical-lighting cannot be used with operational snapshots")
    if sum(x is not None for x in (args.image, args.video, args.camera, args.snapshot)) + int(args.pi_camera) + int(args.configured_camera) > 1:
        parser.error("choose only one of --image, --video, --camera, --snapshot, --pi-camera, --configured-camera")
    if args.diagnose:
        print("\n".join(diagnostic_lines()))
        return 0
    try:
        import tkinter as tk
    except ImportError as exc:
        parser.exit(2, f"Tkinter is unavailable: {exc}. "
                       "On Ubuntu/WSL install python3-tk.\n")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        guide = (" In WSL2, update WSLg and ensure DISPLAY is set; "
                 "see docs/desktop-testing.md#windows-subsystem-for-linux-wsl2."
                 if is_wsl() else "")
        parser.exit(2, f"Could not start desktop GUI: {exc}.{guide}\n")
    config = load_config(args.config)
    profile = None
    name = None
    if args.profile:
        config, profile, name = import_profile(load_document(args.profile), config)
    app = DesktopApp(root, config, args.config, physical_lighting=args.physical_lighting)
    if profile is not None:
        app.sort_profile = profile
        app.profile_workspace.set_active(profile, args.profile)
    if name is not None:
        app.profile_name.set(name)
    if args.image:
        app.live.set(False)
        app.start_source(SourceSpec("image", args.image))
    elif args.configured_camera:
        app.start_source(SourceSpec("configured"))
    elif args.pi_camera:
        app.start_source(SourceSpec("picamera"))
    elif args.snapshot:
        app.live.set(False)  # Never run duplicate inference by default.
        app.rate.set("30")
        app.start_source(SourceSpec("snapshot", args.snapshot))
    elif args.video:
        app.start_source(SourceSpec("video", args.video))
    elif args.camera is not None:
        app.source_index.set(args.camera)
        app.start_webcam()
    elif not any((args.image, args.video, args.camera is not None,
                  args.pi_camera, args.configured_camera)):
        # The appliance's main screen is a monitor, never a second camera owner.
        if Path(DEFAULT_PREVIEW).parent.is_dir():
            app.live.set(False)
            app.rate.set("30")
            app.start_source(SourceSpec("snapshot", DEFAULT_PREVIEW))
    root.mainloop()


if __name__ == "__main__":
    raise SystemExit(main())

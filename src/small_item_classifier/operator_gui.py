"""Single-purpose operator GUI: service-owned video, automatic, injected or developer-preview sorting.

This process never instantiates a camera, serial port, or LED driver.
"""
import argparse
import colorsys
import hashlib
from copy import deepcopy
import json
import queue
from pathlib import Path
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from .config import load_config, validate_config
from .builtin_profiles import PRESETS, stage_builtin_profile
from .desktop_core import SnapshotSource
from .operational_control import (DEFAULT_PREVIEW, DEFAULT_SOCKET, DEFAULT_STATE,
                                  request_control)
from .operational_profile import export_profile
from .profile_document import ProfileDraft, read_profile, save_profile_document
from .production_view import ProductionView


class OperatorApp:
    def __init__(self, root, *, config_path=None, snapshot=DEFAULT_PREVIEW,
                 state=DEFAULT_STATE, control=DEFAULT_SOCKET):
        self.root = root
        self.root.title("Small Item Classifier — Operator")
        self.root.geometry("1190x770")
        self.root.minsize(880, 590)
        self.control_path = control
        self.state_path = Path(state)
        self.stream = SnapshotSource(snapshot, max_age_s=3)
        self.pending_stream = SnapshotSource(str(Path(snapshot).with_name("injection-preview.jpg")),
                                             max_age_s=120)
        self.current = None
        self.current_revision = None
        self.photo = None
        self.display_bounds = (0, 0, 1, 1)
        self.drawing = None
        self.annotated_box = None
        self.pending_id = None
        self.injection = {}
        self.latest_state = {}
        self.last_status = ""
        self.last_result_number = None
        self.cached_queue = None
        self.live_signature = None
        self._rule_snapshot = None
        self._rule_edit_index = None
        self._profile_error = None
        self.led_job = None
        self._led_lock = threading.Lock()
        self._led_running = False
        self._led_queued = None
        self._led_results = queue.SimpleQueue()
        self._led_revision = 0
        self._profile_epoch = 0
        self._updating = False
        base = load_config(config_path)
        initial = export_profile(base, name="Machine configuration")
        try:
            response = request_control({"type": "get_active"}, control, timeout=1.5)
            if not response["ok"]:
                raise ValueError(response.get("error", "get_active rejected"))
            initial = response["profile"]
            self.injection = response.get("injection", {})
            self.live_signature = self._signature(initial)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.last_status = f"Service unavailable: {exc}"
        self.profile = ProfileDraft(initial)
        self.mode = tk.StringVar(value=self.injection.get("mode", "automated"))
        self.profile_title = tk.StringVar()
        self.profile_activation = tk.StringVar()
        self.status = tk.StringVar(value=self.last_status or "Connected to classifier service")
        self.result_text = tk.StringVar(value="Waiting for classification requests")
        self.developer_text = tk.StringVar(value="Waiting for preview classification…")
        self.connection_text = tk.StringVar(value="Service state: checking…")
        self.led_text = tk.StringVar(value="LED state: waiting for service feedback")
        self.method = tk.StringVar()
        self.rule_id = tk.StringVar()
        self.rule_label = tk.StringVar()
        self.rule_hue = tk.StringVar()
        self.rule_tolerance = tk.StringVar()
        self.rule_area = tk.StringVar()
        self.rule_concentration = tk.StringVar()
        self.rule_saturation = tk.StringVar()
        self.rule_value = tk.StringVar()
        self.class_input = tk.StringVar(value="0")
        self.preload = tk.StringVar()
        fixed = self.injection.get("fixed_class")
        self.fixed_enabled = tk.BooleanVar(value=fixed is not None)
        self.fixed_input = tk.StringVar(value=str(fixed if fixed is not None else 1))
        self.continuous_enabled = tk.BooleanVar(value=self.injection.get("continuous_enabled", False))
        self.continuous_dir = tk.StringVar(value=self.injection.get(
            "continuous_directory", "/var/lib/small-item-classifier/datasets/continuous"))
        self.continuous_interval = tk.StringVar(value=str(self.injection.get("continuous_interval_s", 1.0)))
        self.capture_status = tk.StringVar(value="Capture writer idle")
        self.manual_capture_status = tk.StringVar(value="Manual capture idle")
        self.manual_capture_id = None
        self.fixed_status = tk.StringVar(value="Fixed class inactive")
        self.object_id = tk.StringVar()
        self.queue_policy = tk.StringVar(value=self.injection.get("queue_policy", "fifo"))
        self.annotation_enabled = tk.BooleanVar(
            value=self.injection.get("annotation_enabled", False))
        self.dataset_dir = tk.StringVar(value=self.injection.get(
            "annotation_directory", "/var/lib/small-item-classifier/datasets/injection"))
        self.trust_injected_labels = tk.BooleanVar(value=self.injection.get("trust_injected_labels", False))
        self.capture_group = tk.StringVar(value=self.injection.get("capture_group", ""))
        self.annotation_status = tk.StringVar(value="Training capture idle")
        self.train_dir = tk.StringVar(value=self.dataset_dir.get())
        self.output_dir = tk.StringVar(value=str(Path(self.dataset_dir.get()).parent.parent / "models/trained"))
        self.engine = tk.StringVar(value="forest")
        self.cv_folds = tk.StringVar(value="3")
        self.epochs = tk.StringVar(value="12")
        self.trees = tk.StringVar(value="40")
        self.features = tk.StringVar(value="rgb-hsv-hist-v1")
        self.pretrained = tk.BooleanVar(value=False)
        self.freeze_features = tk.BooleanVar(value=False)
        self.augment = tk.BooleanVar(value=False)
        self.training_process = None
        self.model_path = tk.StringVar()
        self.confidence = tk.StringVar(value="0.7")
        self.hue = tk.DoubleVar(value=0)
        self.saturation = tk.DoubleVar(value=0)
        self.value = tk.DoubleVar(value=100)
        self.brightness = tk.DoubleVar(value=100)
        self.led_enabled = tk.BooleanVar(value=False)
        self.production_active = False
        self._stream_lease_at = 0.0
        self._stream_lease_thread = None
        self._build()
        for var in self._rule_variables():
            var.trace_add("write", lambda *_: self._changed() if not self._updating else None)
        self._populate()
        self._poll()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    @staticmethod
    def _signature(document):
        # Training provenance is validated on apply; compare the active settings.
        payload = json.dumps({key: document.get(key) for key in
                              ("format", "name", "config", "color_sort")},
                             sort_keys=True, default=str)
        return hashlib.sha256(payload.encode()).hexdigest()

    @property
    def config(self):
        return self.profile.draft["config"]

    def _send(self, action):
        answer = request_control(action, self.control_path, timeout=3)
        if not answer.get("ok"):
            raise ValueError(answer.get("error", "classifier rejected command"))
        if "injection" in answer:
            self.injection = answer["injection"]
        return answer

    def _do(self, action, message):
        try:
            response = self._send(action)
            self.status.set(message)
            return response
        except (OSError, ValueError, TypeError) as exc:
            self.status.set(f"Error: {exc}")
            return None

    def _build(self):
        top = self.top = ttk.Frame(self.root, padding=(12, 8))
        top.pack(fill="x")
        ttk.Label(top, text="CLASSIFIER", font=("TkDefaultFont", 15, "bold")).pack(side="left")
        ttk.Label(top, text="Execution").pack(side="left", padx=(20, 6))
        self.mode_select = ttk.Combobox(top, textvariable=self.mode, width=13, state="readonly",
                                        values=("automated", "injectable", "developer"))
        self.mode_select.pack(side="left")
        self.mode_select.bind("<<ComboboxSelected>>", self._set_mode)
        ttk.Label(top, textvariable=self.profile_title, width=42, anchor="e").pack(side="right")
        ttk.Label(top, textvariable=self.connection_text, width=38, anchor="w").pack(side="left", padx=8)

        toolbar = self.toolbar = ttk.Frame(self.root, padding=(12, 0, 12, 8))
        toolbar.pack(fill="x")
        for title, callback in (("Load JSON/TOML", self.load_profile),
                                ("Save", self.save_profile),
                                ("Save as…", self.save_profile_as),
                                ("Apply Profile", self.apply_profile),
                                ("Reload Active Profile", self.refresh_profile)):
            ttk.Button(toolbar, text=title, command=callback).pack(side="left", padx=(0, 6))
        ttk.Button(toolbar, text="Production mode", command=self.enter_production).pack(side="right")
        ttk.Label(toolbar, textvariable=self.profile_activation, width=25, anchor="w",
                  font=("TkDefaultFont", 10, "bold")).pack(side="left", padx=6)
        presets = self.presets = ttk.Frame(self.root, padding=(12, 0, 12, 6))
        presets.pack(fill="x")
        ttk.Label(presets, text="Built-in sorting profiles").pack(side="left", padx=(0, 8))
        self.builtin_choice = tk.StringVar(value="Localized HSV — generous")
        ttk.Combobox(presets, textvariable=self.builtin_choice, state="readonly",
                     values=tuple(PRESETS), width=32).pack(side="left")
        ttk.Button(presets, text="Stage preset", command=self.load_builtin).pack(side="left", padx=6)
        ttk.Label(presets, text="Preserves camera, UART and lighting; apply separately.").pack(side="left")
        self.work = ttk.Panedwindow(self.root, orient="horizontal")
        self.work.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.left = ttk.Frame(self.work)
        self.right = ttk.Frame(self.work)
        self.work.add(self.left, weight=3)
        self.work.add(self.right, weight=2)
        ttk.Label(self.left, text="CAMERA · SERVICE STREAM", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        self.canvas = tk.Canvas(self.left, bg="#111820", highlightthickness=0,
                                cursor="crosshair", height=340)
        self.canvas.pack(fill="both", expand=True, pady=(6, 4))
        self.canvas.bind("<ButtonPress-1>", self._drag_start)
        self.canvas.bind("<B1-Motion>", self._drag_move)
        self.canvas.bind("<ButtonRelease-1>", self._drag_finish)
        self.canvas.bind("<Configure>", lambda _: self._render())
        self.crop_note = tk.StringVar(value="")
        ttk.Label(self.left, textvariable=self.crop_note, wraplength=480).pack(anchor="w", pady=2)
        self.prompt = ttk.LabelFrame(self.left, text="Pending ESP32 sorting request", padding=9)
        ttk.Label(self.prompt, text="Class character / reject = 0").grid(row=0, column=0, sticky="w")
        ttk.Entry(self.prompt, textvariable=self.class_input, width=7).grid(row=0, column=1, padx=7)
        ttk.Button(self.prompt, text="Respond to ESP32", command=self.submit_class).grid(row=0, column=2)
        ttk.Label(self.prompt, text="Physical object ID").grid(row=1, column=0, sticky="w", pady=(6,0))
        ttk.Entry(self.prompt, textvariable=self.object_id, width=23).grid(
            row=1, column=1, columnspan=2, sticky="ew", pady=(6,0))
        ttk.Label(self.prompt, text="Enter physical object ID for training; reuse it for the same item. Box optional.",
                  wraplength=440).grid(row=2, column=0, columnspan=3, sticky="w", pady=(5,0))
        self.queue_box = ttk.LabelFrame(self.left, text="Preloaded classes", padding=8)
        self.led_box = ttk.LabelFrame(self.left, text="Live LED · HSV and brightness", padding=8)
        self.led_box.pack(fill="x", pady=(7, 0))
        ttk.Checkbutton(self.led_box, text="Enabled", variable=self.led_enabled,
                        command=self._schedule_led).grid(row=0, column=0, sticky="w")
        for row, label, var, limit in ((1, "Hue", self.hue, 359),
                                        (2, "Saturation", self.saturation, 100),
                                        (3, "Value", self.value, 100),
                                        (4, "Brightness", self.brightness, 100)):
            ttk.Label(self.led_box, text=label).grid(row=row, column=0, sticky="w", padx=(0, 8))
            scale = ttk.Scale(self.led_box, from_=0, to=limit, variable=var,
                              command=lambda _: self._schedule_led())
            scale.grid(row=row, column=1, sticky="ew")
        ttk.Button(self.led_box, text="Resend selected color", command=self.resend_led).grid(
            row=0, column=1, sticky="e", padx=4)
        ttk.Label(self.led_box, textvariable=self.led_text, wraplength=500).grid(
            row=5, column=0, columnspan=2, sticky="w", pady=(7, 0))
        self.led_box.columnconfigure(1, weight=1)

        self.developer_box = ttk.LabelFrame(self.left, text="DEVELOPER · SIMULATED OUTPUT (not sent)", padding=8)
        ttk.Label(self.developer_box, textvariable=self.developer_text, wraplength=500).pack(anchor="w")
        ttk.Label(self.developer_box, text="Uses the applied Pi profile. Apply edits to test them. "
                  "ESP32 sorting requests receive an error in this mode.", wraplength=500).pack(anchor="w")
        self.auto_panel = ttk.Frame(self.right)
        self.inject_panel = ttk.Frame(self.right)
        ttk.Label(self.auto_panel, text="AUTOMATED CLASSIFICATION", font=(
            "TkDefaultFont", 11, "bold")).pack(anchor="w")
        method_row = ttk.Frame(self.auto_panel)
        method_row.pack(fill="x", pady=(8, 7))
        ttk.Label(method_row, text="Sorting method").pack(side="left", padx=(0, 8))
        methods = ttk.Combobox(method_row, textvariable=self.method, state="readonly",
                               values=("hsv", "localized_hsv_legacy", "localized_hsv", "auto_object_hsv",
                                       "classical", "onnx"), width=23)
        methods.pack(side="left", fill="x", expand=True)
        methods.bind("<<ComboboxSelected>>", self._method_changed)
        self.hue_panel = ttk.LabelFrame(self.auto_panel, text="Hue rules · first match wins", padding=8)
        self.hue_panel.pack(fill="both", expand=True)
        listframe = ttk.Frame(self.hue_panel)
        listframe.pack(fill="both", expand=True)
        self.rules = tk.Listbox(listframe, height=8, exportselection=False)
        self.rules.pack(side="left", fill="both", expand=True)
        self.rules.bind("<<ListboxSelect>>", self._select_rule)
        scroll = ttk.Scrollbar(listframe, orient="vertical", command=self.rules.yview)
        scroll.pack(side="right", fill="y")
        self.rules.config(yscrollcommand=scroll.set)
        actions = ttk.Frame(self.hue_panel)
        actions.pack(fill="x", pady=5)
        for title, fn in (("Add", self.add_rule), ("Remove", self.remove_rule),
                          ("↑ Priority", lambda: self.move_rule(-1)),
                          ("↓ Priority", lambda: self.move_rule(1))):
            ttk.Button(actions, text=title, command=fn).pack(side="left", padx=2)
        fields = ttk.Frame(self.hue_panel)
        fields.pack(fill="x")
        for row, (name, var) in enumerate((("Class ID", self.rule_id),
                                           ("Label", self.rule_label),
                                           ("Hue (0–179)", self.rule_hue),
                                           ("Tolerance (HSV bins)", self.rule_tolerance),
                                           ("Minimum area (px)", self.rule_area),
                                           ("Min concentration", self.rule_concentration),
                                            ("Min saturation (0–255)", self.rule_saturation),
                                            ("Min brightness (0–255)", self.rule_value))):
            ttk.Label(fields, text=name).grid(row=row, column=0, sticky="w", pady=2)
            ttk.Entry(fields, textvariable=var, width=20).grid(
                row=row, column=1, sticky="ew", pady=2)
        fields.columnconfigure(1, weight=1)
        ttk.Label(fields, text="Blank saturation/brightness = inherit global threshold",
                  wraplength=320).grid(row=8, column=0, columnspan=2, sticky="w")
        ttk.Button(self.hue_panel, text="Update selected rule", command=self.update_rule).pack(
            fill="x", pady=(7, 0))
        self.detector_button = ttk.Button(self.hue_panel, text="Object detection settings…",
                                          command=self.edit_detector_settings)
        self.model_panel = ttk.LabelFrame(self.auto_panel, text="Model training and deployment", padding=8)
        ttk.Label(self.model_panel, text="Training images are full-frame; crop is applied during training.",
                  wraplength=320).pack(anchor="w")
        self._directory_row(self.model_panel, "Annotated dataset", self.train_dir)
        self._directory_row(self.model_panel, "Training output", self.output_dir)
        options = ttk.Frame(self.model_panel)
        options.pack(fill="x", pady=4)
        ttk.Label(options, text="Engine").pack(side="left")
        ttk.Combobox(options, textvariable=self.engine, state="readonly", width=16,
                     values=("forest", "tree", "logistic", "cnn", "mobilenet")).pack(side="left", padx=5)
        ttk.Label(options, text="CV folds").pack(side="left")
        ttk.Entry(options, textvariable=self.cv_folds, width=4).pack(side="left", padx=5)
        for label, variable in (("Epochs", self.epochs), ("Trees", self.trees)):
            row = ttk.Frame(self.model_panel)
            row.pack(fill="x", pady=2)
            ttk.Label(row, text=label).pack(side="left")
            ttk.Entry(row, textvariable=variable, width=8).pack(side="right")
        ttk.Combobox(self.model_panel, textvariable=self.features, state="readonly",
                     values=("rgb-hsv-hist-v1", "rgb-hsv-geometry-v2")).pack(fill="x")
        for label, variable in (("Pretrained MobileNet (download if uncached)", self.pretrained),
                                ("Freeze pretrained feature extractor", self.freeze_features),
                                ("90-degree rotation augmentation (invariant classes only)", self.augment)):
            ttk.Checkbutton(self.model_panel, text=label, variable=variable).pack(anchor="w")
        ttk.Button(self.model_panel, text="Train dataset (background process)",
                   command=self.train).pack(fill="x", pady=5)
        ttk.Label(self.model_panel, text="Trained model artifact path").pack(anchor="w")
        ttk.Entry(self.model_panel, textvariable=self.model_path).pack(fill="x")
        threshold = ttk.Frame(self.model_panel)
        threshold.pack(fill="x", pady=5)
        ttk.Label(threshold, text="Confidence threshold").pack(side="left")
        ttk.Entry(threshold, textvariable=self.confidence, width=8).pack(side="left", padx=8)
        ttk.Button(self.model_panel, text="Use model in staged profile",
                   command=self.use_model).pack(fill="x")
        self.model_warning = tk.StringVar()
        ttk.Label(self.model_panel, textvariable=self.model_warning, foreground="#b65b18",
                  wraplength=320).pack(anchor="w", pady=6)

        ttk.Label(self.inject_panel, text="INJECTABLE EXECUTION", font=(
            "TkDefaultFont", 11, "bold")).pack(anchor="w")
        ttk.Label(self.inject_panel, text="Incoming ESP32 requests wait for a class. "
                  "Preloaded entries are consumed automatically.", wraplength=340).pack(
            anchor="w", pady=(8, 10))
        queue_box = self.queue_box
        row = ttk.Frame(queue_box)
        row.pack(fill="x")
        self.preload_entry = ttk.Entry(row, textvariable=self.preload, exportselection=False)
        self.preload_entry.pack(side="left", fill="x", expand=True)
        self.preload_entry.bind("<Return>", self._enqueue_key)
        self.preload_entry.bind("<KP_Enter>", self._enqueue_key)
        ttk.Button(row, text="Add", command=self.enqueue).pack(side="left", padx=4)
        ttk.Label(queue_box, text="Enter 123 or 1,2,3; press Enter to repeat (0 = reject)").pack(anchor="w", pady=4)
        fixed_row = ttk.Frame(queue_box)
        fixed_row.pack(fill="x")
        ttk.Checkbutton(fixed_row, text="Always send class", variable=self.fixed_enabled,
                        command=self.set_fixed_class).pack(side="left")
        self.fixed_entry = ttk.Entry(fixed_row, textvariable=self.fixed_input, width=4)
        self.fixed_entry.pack(side="left", padx=4)
        self.fixed_entry.bind("<Return>", lambda _: self.set_fixed_class())
        ttk.Button(fixed_row, text="Apply", command=self.set_fixed_class).pack(side="left")
        ttk.Label(queue_box, textvariable=self.fixed_status).pack(anchor="w")
        ttk.Combobox(queue_box, textvariable=self.queue_policy, state="readonly",
                     values=("fifo", "lifo")).pack(fill="x")
        self.queue_policy.trace_add("write", lambda *_: self.set_policy())
        self.queue_list = tk.Listbox(queue_box, height=7)
        self.queue_list.pack(fill="x", pady=5)
        ttk.Button(queue_box, text="Clear queue", command=self.clear_queue).pack(fill="x")
        annotation_box = ttk.LabelFrame(self.inject_panel, text="Dataset annotation", padding=8)
        annotation_box.pack(fill="x", pady=(12, 0))
        ttk.Checkbutton(annotation_box, text="Capture training data",
                        variable=self.annotation_enabled, command=self.set_annotation).pack(anchor="w")
        self.annotation_settings = ttk.Frame(annotation_box)
        self.annotation_settings.pack(fill="x")
        self._directory_row(self.annotation_settings, "Service dataset directory", self.dataset_dir)
        ttk.Label(self.annotation_settings, text="Collection group (same physical items = same group)").pack(anchor="w")
        ttk.Entry(self.annotation_settings, textvariable=self.capture_group).pack(fill="x")
        ttk.Checkbutton(self.annotation_settings, text="Trust fixed / queued class labels",
                        variable=self.trust_injected_labels, command=self.set_annotation).pack(anchor="w")
        ttk.Button(self.annotation_settings, text="Apply dataset settings",
                   command=self.set_annotation).pack(fill="x")
        ttk.Label(annotation_box, text="Requires service-writable storage under "
                  "/var/lib/small-item-classifier/datasets. Without an operator-drawn "
                  "object box, class-only training is possible with a physical object ID. "
                  "For trusted fixed/queued labels, use a new collection group only for disjoint physical items.",
                  wraplength=330).pack(anchor="w", pady=6)
        ttk.Label(annotation_box, textvariable=self.annotation_status, wraplength=330).pack(anchor="w")
        capture_box = ttk.LabelFrame(self.inject_panel, text="Raw image capture", padding=8)
        capture_box.pack(fill="x", pady=(8, 0))
        self._directory_row(capture_box, "Output folder", self.continuous_dir)
        interval_row = ttk.Frame(capture_box)
        interval_row.pack(fill="x", pady=4)
        ttk.Label(interval_row, text="Interval (s)").pack(side="left")
        ttk.Entry(interval_row, textvariable=self.continuous_interval, width=7).pack(side="left", padx=4)
        ttk.Checkbutton(capture_box, text="Capture continuously", variable=self.continuous_enabled,
                        command=self.set_continuous).pack(anchor="w")
        ttk.Button(capture_box, text="Apply capture settings", command=self.set_continuous).pack(fill="x")
        self.manual_capture_button = ttk.Button(capture_box, text="Capture and Save Image",
                                                 command=self.capture_image)
        self.manual_capture_button.pack(fill="x", pady=(5, 0))
        ttk.Label(capture_box, textvariable=self.manual_capture_status, wraplength=330).pack(
            anchor="w", pady=4)
        ttk.Label(capture_box, text="Full-frame PNGs, unlabeled; independent of ESP32 requests.",
                  wraplength=330).pack(anchor="w")
        ttk.Label(capture_box, textvariable=self.capture_status, wraplength=330).pack(anchor="w", pady=4)
        self.production = ProductionView(self.root, self.state_path.parent / "sort-history", self.exit_production)
        bottom = self.bottom = ttk.Frame(self.root, padding=(12, 0, 12, 10))
        bottom.pack(fill="x")
        # Fixed-height status rows cannot resize panes as messages change.
        ttk.Label(bottom, textvariable=self.result_text, width=100, anchor="w").pack(fill="x")
        ttk.Label(bottom, textvariable=self.status, width=100, anchor="w").pack(fill="x", pady=(3,0))

    def enter_production(self):
        # Monitoring cannot silently change the machine execution mode or hide
        # an outstanding manual request.
        if self.mode.get() != "automated" or self.injection.get("mode") != "automated":
            self.status.set("Select Automated execution before opening production mode")
            return
        self.production_active = True
        for panel in (self.top, self.toolbar, self.presets, self.work, self.bottom):
            panel.pack_forget()
        self.production.pack(fill="both", expand=True)
        self.production.update_state(self.latest_state, self.current, self.current_revision,
                                     fresh=False)

    def exit_production(self):
        if not self.production_active:
            return
        self.production_active = False
        self.production.pack_forget()
        self.top.pack(fill="x")
        self.toolbar.pack(fill="x")
        self.presets.pack(fill="x")
        self.work.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.bottom.pack(fill="x")
        self.current_revision = None

    def _directory_row(self, parent, label, variable):
        ttk.Label(parent, text=label).pack(anchor="w", pady=(5,0))
        row = ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=variable).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="…", width=3,
                   command=lambda: self._choose_directory(variable)).pack(side="left", padx=3)

    def _choose_directory(self, variable):
        path = filedialog.askdirectory(parent=self.root, initialdir=variable.get())
        if path:
            variable.set(path)

    def _populate(self):
        self._updating = True
        self._rule_snapshot = None
        self._rule_edit_index = None
        c = self.config["classifier"]
        self.method.set("localized_hsv_legacy" if c["backend"] == "localized_hsv"
                        and not c.get("ordered_priority", False) else c["backend"])
        self.model_path.set(c.get("model") or "")
        self.confidence.set(str(c.get("threshold", 0.7)))
        self.rules.delete(0, "end")
        for rule in c["classes"]:
            self.rules.insert("end", f'{rule["id"]} — {rule["label"]}')
        if c["classes"]:
            self.rules.selection_set(0)
            self._select_rule()
        light = self.config["lighting"]
        h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in light["rgb"]))
        # Keep the editable HSV/brightness decomposition in the profile.
        # RGB alone cannot reconstruct two independent Value/Brightness knobs.
        editor = light.get("editor", {})
        self.hue.set(editor.get("hue_deg", round(h * 359)))
        self.saturation.set(editor.get("saturation_pct", round(s * 100)))
        self.value.set(editor.get("value_pct", round(v * 100)))
        self.brightness.set(editor.get("brightness_pct", 100))
        self.led_enabled.set(light["enabled"])
        self._updating = False
        self._display_mode()
        self._set_dirty_status()

    def _set_dirty_status(self):
        origin = self.profile.path.name if self.profile.path else self.profile.draft.get("name", "service / unsaved")
        origin = origin if len(origin) <= 25 else origin[:22] + "…"
        pending = self._rule_pending()
        staged = "MODIFIED IN MEMORY" if self.profile.dirty or pending else "LOADED"
        self.profile_title.set(f"{origin} · {staged}")
        if self._profile_error:
            live = self._profile_error
        elif self.live_signature is None:
            live = "ACTIVE PROFILE UNVERIFIED"
        elif pending or self.live_signature != self._signature(self.profile.draft):
            live = "NOT APPLIED"
        else:
            live = "APPLIED"
        self.profile_activation.set(live)
        self.model_warning.set("CROP CHANGED — retrain model before applying."
                               if self.profile.invalid_model_crop() else "")

    def _changed(self):
        self._set_dirty_status()

    def _display_mode(self):
        self.auto_panel.pack_forget()
        self.inject_panel.pack_forget()
        self.prompt.pack_forget()
        self.queue_box.pack_forget()
        self.developer_box.pack_forget()
        if self.mode.get() in ("automated", "developer"):
            if self.mode.get() == "developer":
                self.developer_box.pack(fill="x", pady=(5, 0), before=self.led_box)
            self.auto_panel.pack(fill="both", expand=True)
            self._method_panel()
        else:
            self.inject_panel.pack(fill="both", expand=True)
            if self.pending_id:
                self.prompt.pack(fill="x", pady=(5, 0), before=self.led_box)
            self.queue_box.pack(fill="x", pady=(5, 0), before=self.led_box)
        self._annotation_controls()
        self._display_crop_note()

    def _annotation_controls(self):
        disabled = not self.annotation_enabled.get()
        for widget in self.annotation_settings.winfo_children():
            for child in ([widget] + list(widget.winfo_children())):
                try:
                    child.configure(state="disabled" if disabled else "normal")
                except tk.TclError:
                    pass

    def _set_mode(self, _=None):
        response = self._do({"type": "set_mode", "mode": self.mode.get()},
                            "Execution mode changed")
        if response is None:
            self.mode.set(self.injection.get("mode", "automated"))
        self.fixed_enabled.set(self.injection.get("fixed_class") is not None)
        self.continuous_enabled.set(self.injection.get("continuous_enabled", False))
        self.developer_text.set("Waiting for preview classification…")
        self._display_mode()
        self._render()

    def _method_panel(self):
        self.hue_panel.pack_forget()
        self.model_panel.pack_forget()
        self.detector_button.pack_forget()
        if self.method.get() in ("hsv", "localized_hsv_legacy", "localized_hsv", "auto_object_hsv"):
            legacy = self.method.get() in ("hsv", "localized_hsv_legacy")
            self.hue_panel.configure(text="Hue rules · nearest hue" if legacy else
                                     "Hue rules · first match wins")
            if self.method.get() not in ("hsv", "auto_object_hsv"):
                self.detector_button.pack(fill="x", pady=(7, 0))
            self.hue_panel.pack(fill="both", expand=True)
        else:
            self.model_panel.pack(fill="both", expand=True)
        self._display_crop_note()

    def _display_crop_note(self):
        if self.mode.get() == "injectable":
            note = "No inference crop; drawn box is annotation only."
        elif self.method.get() == "auto_object_hsv":
            note = ("Object detection searches only the drawn crop. Exactly one object required; first matching hue rule wins."
                    if self.config.get("roi") else "Draw a detection crop before applying this method.")
        elif self.method.get() == "hsv":
            note = "Global HSV computes mean hue inside the crop; the preset geometry guard is independent."
        elif self.method.get() in ("localized_hsv", "localized_hsv_legacy"):
            region = self.config["classifier"].get("region")
            if region is not None:
                note = "HSV uses the profile's detection region. Drag to replace it with a rectangle."
            elif self.config.get("roi") is not None:
                note = "HSV searches only the configured crop. Drag to change it, then Apply Profile."
            else:
                note = "HSV searches the full frame. Drag to restrict detection, then Apply Profile."
        else:
            note = "Crop used for model training and inference. Changing it invalidates a model."
        if self.mode.get() != "injectable" and self.method.get() == "localized_hsv_legacy":
            note = "Legacy: detect dominant saturated component, then nearest hue. " + note
        self.crop_note.set(note)

    def _method_changed(self, _=None):
        c = self.config["classifier"]
        method = self.method.get()
        c["backend"] = "localized_hsv" if method == "localized_hsv_legacy" else method
        if c["backend"] == "localized_hsv":
            c["ordered_priority"] = method != "localized_hsv_legacy"
        elif c["backend"] == "auto_object_hsv":
            # Rectangular crop is explicit; never silently use a legacy shape.
            c["region"] = None
            c["ordered_priority"] = True
        self.profile.draft["color_sort"] = None
        self._method_panel()
        self._changed()

    def edit_detector_settings(self):
        """Stage the original shared foreground/geometry thresholds."""
        dialog = tk.Toplevel(self.root)
        dialog.title("Localized HSV · object detection")
        dialog.transient(self.root)
        panel = ttk.Frame(dialog, padding=12)
        panel.pack(fill="both", expand=True)
        c = self.config["classifier"]
        fields = (
            ("min_area", "Minimum area (px²)", 16, int),
            ("max_area_fraction", "Maximum area / ROI area", 0.10, float),
            ("min_saturation", "Minimum saturation (0–255)", 55, int),
            ("min_value", "Minimum value (0–255)", 45, int),
            ("open_kernel", "Opening kernel (odd px)", 1, int),
            ("close_kernel", "Closing kernel (odd px)", 3, int),
            ("max_center_distance_fraction", "Maximum center distance / diagonal", 0.65, float),
            ("distance_weight", "Center distance weight", 0.5, float),
            ("min_dominance_ratio", "Dominance ratio (legacy only)", 1.6, float),
        )
        entries = {}
        for row, (key, label, default, cast) in enumerate(fields):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", pady=2)
            var = tk.StringVar(value=str(c.get(key, default)))
            ttk.Entry(panel, textvariable=var, width=12).grid(row=row, column=1, padx=8)
            entries[key] = (var, cast)
        center = c.get("expected_center")
        center_var = tk.StringVar(value="" if center is None else ", ".join(map(str, center)))
        ttk.Label(panel, text="Expected center (x, y; 0–1; blank = ROI center)").grid(
            row=len(fields), column=0, sticky="w")
        ttk.Entry(panel, textvariable=center_var, width=12).grid(row=len(fields), column=1)
        error = tk.StringVar()
        ttk.Label(panel, textvariable=error, wraplength=420).grid(
            row=len(fields)+1, column=0, columnspan=2, sticky="w")
        def stage():
            try:
                changes = {key: cast(var.get()) for key, (var, cast) in entries.items()}
                changes["expected_center"] = ([float(v.strip()) for v in center_var.get().split(",")]
                                              if center_var.get().strip() else None)
                candidate = deepcopy(self.config)
                candidate["classifier"].update(changes)
                validate_config(candidate)
                c.update(changes)
                self.profile.draft["color_sort"] = None
                self._changed()
                self.status.set("Detection settings staged; Apply Profile to activate")
                dialog.destroy()
            except (TypeError, ValueError) as exc:
                error.set(str(exc))
        ttk.Button(panel, text="Stage settings", command=stage).grid(
            row=len(fields)+2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        dialog.grab_set()

    def _rule_index(self):
        selected = self.rules.curselection()
        return selected[0] if selected else None

    def _rule_variables(self):
        return (self.rule_id, self.rule_label, self.rule_hue, self.rule_tolerance,
                self.rule_area, self.rule_concentration,
                self.rule_saturation, self.rule_value)

    def _rule_pending(self):
        return (self._rule_snapshot is not None and self._rule_edit_index is not None
                and tuple(v.get() for v in self._rule_variables()) != self._rule_snapshot)

    def _select_rule(self, _=None):
        idx = self._rule_index()
        previous = self._rule_edit_index
        if not self._updating and self._rule_pending() and previous == idx:
            return
        if not self._updating and self._rule_pending() and previous != idx:
            if not self.update_rule(index=previous, preserve_selection=True):
                self.rules.selection_clear(0, "end")
                self.rules.selection_set(previous)
                return
        if idx is None or idx >= len(self.config["classifier"]["classes"]):
            self._rule_snapshot = None
            self._rule_edit_index = None
            return
        self._rule_edit_index = idx
        rule = self.config["classifier"]["classes"][idx]
        for var, value in ((self.rule_id, rule["id"]), (self.rule_label, rule["label"]),
                           (self.rule_hue, rule.get("hue", 0)),
                           (self.rule_tolerance, rule.get("hue_tolerance", 14)),
                           (self.rule_area, rule.get("min_area", 16)),
                           (self.rule_concentration, rule.get("min_concentration", 0.72)),
                           (self.rule_saturation, rule.get("min_saturation", "")),
                           (self.rule_value, rule.get("min_value", ""))):
            var.set(str(value))
        self._rule_snapshot = tuple(v.get() for v in self._rule_variables())
        if not self._updating:
            self._changed()

    def update_rule(self, index=None, preserve_selection=False):
        idx = self._rule_edit_index if index is None else index
        if idx is None:
            return False
        try:
            row = {**self.config["classifier"]["classes"][idx], "id": int(self.rule_id.get()), "label": self.rule_label.get().strip(),
                   "hue": float(self.rule_hue.get()),
                   "hue_tolerance": float(self.rule_tolerance.get()),
                   "min_area": int(self.rule_area.get()),
                   "min_concentration": float(self.rule_concentration.get())}
            if (not row["label"] or not 1 <= row["id"] <=
                (9 if self.config["serial"].get("protocol") == "byte" else 65535)
                or not 0 <= row["hue"] < 180 or not 0 < row["hue_tolerance"] <= 90
                or row["min_area"] < 1 or not 0 <= row["min_concentration"] <= 1):
                raise ValueError("invalid ID, label, hue, tolerance, area or concentration")
            for key, var in (("min_saturation", self.rule_saturation),
                             ("min_value", self.rule_value)):
                raw = var.get().strip()
                if not raw:
                    row.pop(key, None)
                    continue
                threshold = float(raw)
                if not 0 <= threshold <= 255:
                    raise ValueError(f"{key} must be between 0 and 255")
                row[key] = int(threshold) if threshold.is_integer() else threshold
            rules = self.config["classifier"]["classes"]
            if any(x["id"] == row["id"] for j, x in enumerate(rules) if j != idx):
                raise ValueError("duplicate class ID")
            rules[idx] = row
            self.config["classifier"]["ordered_priority"] = self.method.get() != "localized_hsv_legacy"
            self.profile.draft["color_sort"] = None
            selected = self._rule_index()
            self.rules.delete(idx)
            self.rules.insert(idx, f'{row["id"]} — {row["label"]}')
            self.rules.selection_clear(0, "end")
            if not preserve_selection or selected is not None:
                self.rules.selection_set(selected if preserve_selection else idx)
            self._rule_snapshot = tuple(v.get() for v in self._rule_variables())
            self._changed()
            return True
        except ValueError as exc:
            self.status.set(f"Rule error: {exc}")
            return False

    def add_rule(self):
        if self._rule_pending() and not self.update_rule():
            return
        rules = self.config["classifier"]["classes"]
        limit = 9 if self.config["serial"].get("protocol") == "byte" else 65535
        unused = next((i for i in range(1, limit + 1)
                       if all(x["id"] != i for x in rules)), None)
        if unused is None:
            self.status.set("No unused class IDs available")
            return
        rules.append({"id": unused, "label": "New class", "hue": 0, "hue_tolerance": 14})
        self.profile.draft["color_sort"] = None
        self.rules.insert("end", f"{unused} — New class")
        self.rules.selection_clear(0, "end")
        self.rules.selection_set("end")
        self._select_rule()
        self._changed()

    def remove_rule(self):
        if self._rule_pending() and not self.update_rule():
            return
        idx = self._rule_index()
        if idx is None or len(self.config["classifier"]["classes"]) <= 1:
            return
        del self.config["classifier"]["classes"][idx]
        self.profile.draft["color_sort"] = None
        self.rules.delete(idx)
        self._rule_snapshot = None
        self._rule_edit_index = None
        self.rules.selection_set(min(idx, len(self.config["classifier"]["classes"]) - 1))
        self._select_rule()
        self._changed()

    def move_rule(self, direction):
        if self._rule_pending() and not self.update_rule():
            return
        idx = self._rule_index()
        if idx is None:
            return
        rules = self.config["classifier"]["classes"]
        dest = idx + direction
        if dest < 0 or dest >= len(rules):
            return
        rules[idx], rules[dest] = rules[dest], rules[idx]
        self.rules.delete(0, "end")
        for row in rules:
            self.rules.insert("end", f'{row["id"]} — {row["label"]}')
        self.rules.selection_set(dest)
        self.profile.draft["color_sort"] = None
        self._select_rule()
        self._changed()

    def load_builtin(self):
        if self._led_busy():
            self.status.set("LED command in progress; retry after acknowledgement")
            return
        if (self.profile.dirty or self._rule_pending()) and not messagebox.askyesno(
                "Discard staged edits?", "Stage a built-in preset and discard unsaved edits?",
                parent=self.root):
            return
        try:
            baseline = self._send({"type": "get_active"})["profile"]["config"]
        except (OSError, ValueError, TypeError, KeyError):
            baseline = self.config
        try:
            document = stage_builtin_profile(self.builtin_choice.get(), baseline)
            self._profile_epoch += 1
            self._profile_error = None
            # No writable path: saving a preset requires Save As, not modifying the release.
            self.profile = ProfileDraft(document)
            self._populate()
            self.status.set("Built-in preset staged only; verify crop and mapping before Apply Profile")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.status.set(f"Cannot stage preset: {exc}")

    def load_profile(self):
        if self._led_busy():
            self.status.set("LED command in progress; load after the service acknowledges it")
            return
        if (self.profile.dirty or self._rule_pending()) and not messagebox.askyesno(
                "Discard staged edits?", "Load another profile and discard unsaved edits?", parent=self.root):
            return
        path = filedialog.askopenfilename(parent=self.root, filetypes=[
            ("Sorting profiles", "*.json *.toml"), ("All files", "*.*")])
        if not path:
            return
        try:
            document = read_profile(path, self.config)
            self._profile_epoch += 1
            self.profile = ProfileDraft(document, path)
            self._populate()
        except Exception as exc:
            self.status.set(f"Cannot load profile: {exc}")

    def save_profile(self):
        if self.profile.path is None:
            return self.save_profile_as()
        self._save(self.profile.path)

    def save_profile_as(self):
        path = filedialog.asksaveasfilename(parent=self.root,
            defaultextension=".json", filetypes=[
                ("JSON", "*.json"), ("TOML", "*.toml")])
        if path:
            self._save(Path(path))

    def _save(self, path):
        try:
            if self._rule_pending() and not self.update_rule():
                return
            save_profile_document(path, self.profile.draft)
            self.profile.mark_saved(path)
            self._set_dirty_status()
            self.status.set(f"Saved {path}; apply separately to update running sorter")
        except (OSError, ValueError, TypeError) as exc:
            self.status.set(f"Save failed: {exc}")

    def _activation_failed(self, message, *, unknown=False):
        self._profile_error = "ACTIVE PROFILE UNVERIFIED" if unknown else "NOT APPLIED"
        self._set_dirty_status()
        self.status.set(message)
        messagebox.showerror("Profile activation", message, parent=self.root)

    def apply_profile(self):
        self._profile_error = None
        if self._led_busy():
            self._activation_failed("LED command in progress; retry after LED acknowledgment")
            return
        if self._rule_pending() and not self.update_rule():
            self._activation_failed(self.status.get())
            return
        applied = self.latest_state.get("led", {})
        if applied.get("enabled") and not self.config["lighting"]["enabled"]:
            if not messagebox.askyesno("Profile disables LEDs",
                "The staged profile disables the currently lit LED ring. "
                "Apply and switch the LEDs off?", parent=self.root):
                return
        if self.profile.invalid_model_crop():
            self._activation_failed("Cannot apply: model crop differs from training crop. Retrain first.")
            return
        self.profile_activation.set("APPLYING…")
        self.root.update_idletasks()
        try:
            before = self._send({"type": "get_active"})["profile"]
            self.live_signature = self._signature(before)
            action = {"type": "apply_profile", "profile": self.profile.draft}
            if self.config["serial"].get("protocol", "byte") == "byte":
                def mapping(document):
                    return sorted((r["id"], r["label"])
                                  for r in document["config"]["classifier"]["classes"])
                old, new = mapping(before), mapping(self.profile.draft)
                if old != new:
                    if not messagebox.askyesno("Confirm physical bin mapping",
                        f"Current outputs: {old}\nStaged outputs: {new}\n\n"
                        "Confirm the sorter is idle and the new output IDs match the physical "
                        "ESP32 bin positions. The UART protocol and firmware are unchanged.",
                        parent=self.root):
                        self._set_dirty_status()
                        return
                    action["ack_class_map_change"] = True
            self._send(action)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            # A timeout may occur after activation; inspect the live service
            # rather than assuming either success or rollback.
            try:
                active = self._send({"type": "get_active"})["profile"]
                self.live_signature = self._signature(active)
            except (OSError, ValueError, TypeError, KeyError):
                self.live_signature = None
                self._activation_failed(f"Apply could not be verified: {exc}", unknown=True)
                return
            if self.live_signature != self._signature(self.profile.draft):
                self._activation_failed(f"Apply failed: {exc}. Staged edits retained.")
                return
        try:
            active = self._send({"type": "get_active"})["profile"]
            self.live_signature = self._signature(active)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.live_signature = None
            self._activation_failed(f"Apply readback failed: {exc}", unknown=True)
            return
        if self.live_signature != self._signature(self.profile.draft):
            self._activation_failed("Runtime readback differs from the staged profile. Edits retained.")
            return
        self._profile_epoch += 1
        self._set_dirty_status()
        self.status.set("Profile applied and verified against running classifier (not persistent on reboot)")

    def refresh_profile(self):
        if self._led_busy():
            self.status.set("LED command in progress; refresh after LED acknowledgment")
            return
        if (self.profile.dirty or self._rule_pending()
                or self.live_signature != self._signature(self.profile.draft)) and not messagebox.askyesno(
                "Discard staged edits?", "Reload the running profile and discard staged edits?", parent=self.root):
            return
        try:
            active = self._send({"type": "get_active"})["profile"]
            self.live_signature = self._signature(active)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.live_signature = None
            self._activation_failed(f"Could not reload running profile: {exc}", unknown=True)
            return
        self._profile_error = None
        self._profile_epoch += 1
        self.profile = ProfileDraft(active)
        self._populate()
        self.status.set("Reloaded active profile from running classifier")

    def _led_busy(self):
        with self._led_lock:
            return (self._led_running or self._led_queued is not None or self.led_job is not None
                    or not self._led_results.empty())

    def _schedule_led(self):
        if self._updating:
            return
        if self.led_job is not None:
            self.root.after_cancel(self.led_job)
        self.led_job = self.root.after(110, self._set_led)

    def resend_led(self):
        if not self.led_enabled.get():
            self.status.set("Enable the ring before resending a color")
            return
        if self.led_job is not None:
            self.root.after_cancel(self.led_job)
            self.led_job = None
        self._set_led(force=True)

    def _set_led(self, force=False):
        """Latest-wins SPI commands run off Tk's video/UI event loop."""
        self.led_job = None
        h, sat, val, brightness = (self.hue.get() / 360, self.saturation.get() / 100,
                                   self.value.get() / 100, self.brightness.get() / 100)
        rgb = [int(round(255 * channel * brightness))
               for channel in colorsys.hsv_to_rgb(h, sat, val)]
        light = deepcopy(self.config["lighting"])
        # Never erase the profile's optical settling delay during preview.
        light.update({
            "enabled": self.led_enabled.get(), "rgb": rgb,
            "editor": {"hue_deg": round(self.hue.get(), 2),
                       "saturation_pct": round(self.saturation.get(), 2),
                       "value_pct": round(self.value.get(), 2),
                       "brightness_pct": round(self.brightness.get(), 2)},
        })
        with self._led_lock:
            self._led_revision += 1
            self._led_queued = (self._led_revision, self._profile_epoch, light,
                                {"type": "set_lighting", "lighting": light,
                                 "force": bool(force)})
            if not self._led_running:
                self._led_running = True
                threading.Thread(target=self._led_worker, daemon=True,
                                 name="sic-led-control").start()
        self.led_text.set(f"Sending RGB {rgb} to classifier service…")

    def _led_worker(self):
        """Coalesce rapid slider events. No Tk calls from the worker."""
        while True:
            with self._led_lock:
                work = self._led_queued
                self._led_queued = None
                if work is None:
                    self._led_running = False
                    return
            revision, epoch, light, command = work
            try:
                response = request_control(command, self.control_path, timeout=3)
                if not response.get("ok"):
                    raise ValueError(response.get("error", "LED command rejected"))
                self._led_results.put((revision, epoch, light, response, None))
            except (OSError, ValueError, TypeError) as exc:
                self._led_results.put((revision, epoch, light, None, str(exc)))

    def _receive_led_results(self):
        while True:
            try:
                revision, epoch, light, response, error = self._led_results.get_nowait()
            except queue.Empty:
                break
            if error:
                self.status.set(f"LED command rejected: {error}")
                continue
            if epoch == self._profile_epoch:
                self.config["lighting"] = light
                if self.profile.draft.get("color_sort") is not None:
                    self.profile.draft["color_sort"]["lighting"] = deepcopy(light)
                self._changed()
            if response.get("led"):
                self._show_led_state(response["led"])
            if revision == self._led_revision:
                self.status.set(f"SPI service acknowledged RGB {light['rgb']} "
                                "(not an optical measurement)")

    def _show_led_state(self, reported):
        if not reported:
            return
        if reported.get("error"):
            self.led_text.set(f"LED driver error: {reported['error']}")
            return
        enabled = reported.get("enabled")
        if not enabled:
            text = "LED OFF · service configuration"
        elif reported.get("spi_acknowledged"):
            text = f"SPI acknowledged RGB {reported.get('rgb')} · driver open"
        else:
            text = "LED configured, but no successful physical SPI acknowledgement"
        milliamps = reported.get("estimated_max_current_ma", 0)
        if enabled:
            text += f" · theoretical upper current ≈{milliamps:.0f} mA"
            if milliamps >= 500:
                text += " · CHECK 5V POWER / UNDERVOLTAGE"
        self.led_text.set(text)

    def set_policy(self):
        if self.mode.get() == "injectable":
            self._do({"type": "set_queue_policy", "policy": self.queue_policy.get()},
                     "Queue discipline updated")

    def _enqueue_key(self, _event):
        self.enqueue()
        return "break"

    def set_fixed_class(self):
        enabled = self.fixed_enabled.get()
        raw = self.fixed_input.get().strip()
        if enabled and (len(raw) != 1 or raw not in "0123456789"):
            self.status.set("Fixed class must be one ASCII digit (0–9)")
            self.fixed_enabled.set(self.injection.get("fixed_class") is not None)
            return
        response = self._do({"type": "set_fixed_class", "enabled": enabled,
                             "class_id": int(raw) if enabled else None},
                            f"Fixed class {raw} enabled" if enabled else "Fixed class disabled")
        active = self.injection.get("fixed_class")
        self.fixed_enabled.set(active is not None)
        if response is None and active is not None:
            self.fixed_input.set(str(active))

    def capture_image(self):
        try:
            response = self._send({"type": "capture_image", "directory": self.continuous_dir.get()})
            self.manual_capture_id = response["request_id"]
            self.manual_capture_status.set("Image captured; waiting for disk write…")
            self.manual_capture_button.configure(state="disabled")
        except (OSError, ValueError, TypeError, KeyError) as exc:
            self.manual_capture_status.set(f"Capture not confirmed: {exc}")

    def _show_manual_capture(self, stats):
        manual = stats.get("manual", {})
        status = manual.get("status")
        self.manual_capture_button.configure(state="disabled" if status == "pending" else "normal")
        if self.manual_capture_id is None:
            return
        if manual.get("request_id") != self.manual_capture_id:
            return
        if status == "saved":
            self.manual_capture_status.set(f"Saved: {manual['path']}")
            self.manual_capture_id = None
        elif status == "failed":
            self.manual_capture_status.set(f"Save failed: {manual.get('error', 'unknown error')}")
            self.manual_capture_id = None

    def set_continuous(self):
        enabled = self.continuous_enabled.get()
        try:
            interval = float(self.continuous_interval.get()) if enabled else None
            if enabled and not 0.2 <= interval <= 3600:
                raise ValueError("interval must be between 0.2 and 3600 seconds")
            self._do({"type": "set_continuous", "enabled": enabled,
                      "directory": self.continuous_dir.get(), "interval_s": interval},
                     "Continuous capture started" if enabled else "Continuous capture stopped")
        except ValueError as exc:
            self.status.set(f"Error: {exc}")
        self.continuous_enabled.set(self.injection.get("continuous_enabled", False))

    def enqueue(self):
        raw = self.preload.get().replace(",", "").replace(" ", "")
        if not raw or any(c not in "0123456789" for c in raw):
            self.status.set("Queue entries must be ASCII class digits 0–9")
            return
        if self._do({"type": "enqueue_classes", "classes": [int(c) for c in raw]},
                    f"Queued {len(raw)} classes"):
            self.preload_entry.focus_set()
            self.preload_entry.selection_range(0, "end")
            self.preload_entry.icursor("end")
            self._show_queue()

    def clear_queue(self):
        if self._do({"type": "clear_queue"}, "Queue cleared"):
            self._show_queue()

    def _show_queue(self):
        queue = self.injection.get("queue", [])
        if queue == self.cached_queue:
            return
        self.cached_queue = list(queue)
        self.queue_list.delete(0, "end")
        for idx, value in enumerate(queue):
            self.queue_list.insert("end", f"{idx + 1}.  {value}")

    def set_annotation(self):
        enabled = self.annotation_enabled.get()
        response = self._do({"type": "set_annotation",
                             "enabled": enabled,
                             "directory": self.dataset_dir.get(),
                             "trust_injected_labels": enabled and self.trust_injected_labels.get(),
                             "capture_group": self.capture_group.get().strip()},
                            "Dataset capture configuration applied")
        self.annotation_enabled.set(self.injection.get("annotation_enabled", False))
        self.trust_injected_labels.set(self.injection.get("trust_injected_labels", False))
        if response is not None:
            self.dataset_dir.set(self.injection.get("annotation_directory", self.dataset_dir.get()))
            self.capture_group.set(self.injection.get("capture_group", self.capture_group.get()))
        self._annotation_controls()

    def submit_class(self):
        if self.pending_id is None:
            self.status.set("No pending ESP32 request")
            return
        try:
            raw = self.class_input.get().strip()
            if len(raw) != 1 or raw not in "0123456789":
                raise ValueError("class response must be one ASCII digit (0–9)")
            class_id = int(raw)
            object_id = self.object_id.get().strip()
            if class_id and self.annotation_enabled.get():
                from .training_data import IDENTIFIER
                if not IDENTIFIER.fullmatch(object_id):
                    raise ValueError("enter a physical object ID (1–100 letters, digits, _, -, .)")
            request = {"type": "submit_class", "request_id": self.pending_id,
                       "class_id": class_id, "object_id": object_id or None}
            if self.annotated_box is not None and self.annotation_enabled.get():
                request["bbox"] = self.annotated_box
            self._send(request)
            self.pending_id = None
            self.annotated_box = None
            self.status.set(f"Responded with class {class_id}")
            self._render()
        except (OSError, ValueError) as exc:
            self.status.set(f"Could not submit class: {exc}")

    def _drag_start(self, event):
        if self.current is not None:
            self.drawing = self._canvas_point(event)

    def _drag_move(self, event):
        if self.drawing is not None:
            self._render(drag=self._canvas_point(event))

    def _drag_finish(self, event):
        if self.drawing is None or self.current is None:
            return
        a = self.drawing
        b = self._canvas_point(event)
        self.drawing = None
        if a is None or b is None:
            return
        x0, y0, x1, y1 = min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1])
        if x1 - x0 < 3 or y1 - y0 < 3:
            return
        box = [x0, y0, x1 - x0, y1 - y0]
        if self.mode.get() == "injectable":
            if self.annotation_enabled.get():
                self.annotated_box = box
                self.status.set(f"Operator annotation bbox: {box}")
        else:
            if self.method.get() in ("localized_hsv", "localized_hsv_legacy"):
                routing = self.profile.draft.get("color_sort")
                if routing is not None:
                    # Keep the imported color/bin mapping consistent with its region.
                    height, width = self.current.shape[:2]
                    region = {"shape": "rectangle", "bounds": box,
                              "margin_px": 0, "reference_size": [width, height]}
                    routing["region"] = deepcopy(region)
                    self.config["classifier"]["region"] = region
                    self.config["roi"] = None
                else:
                    self.config["classifier"]["region"] = None
                    self.config["roi"] = box
                self.status.set("HSV crop staged; Apply Profile to activate")
            else:
                self.config["roi"] = box
                self.status.set(("Object detection crop" if self.method.get() == "auto_object_hsv"
                                 else "Model crop") + " staged; Apply Profile to activate")
            self._display_crop_note()
            self._changed()
        self._render()

    def _canvas_point(self, event):
        x, y, w, h = self.display_bounds
        if w <= 0 or h <= 0 or self.current is None:
            return None
        px = round((event.x - x) * self.current.shape[1] / w)
        py = round((event.y - y) * self.current.shape[0] / h)
        return (min(max(px, 0), self.current.shape[1] - 1),
                min(max(py, 0), self.current.shape[0] - 1))

    def _render(self, drag=None):
        if self.current is None:
            self.canvas.delete("all")
            self.canvas.create_text(self.canvas.winfo_width() // 2,
                                    self.canvas.winfo_height() // 2,
                                    text="Waiting for camera service…", fill="white")
            return
        width = max(1, self.canvas.winfo_width())
        height = max(1, self.canvas.winfo_height())
        frame_h, frame_w = self.current.shape[:2]
        scale = min(width / frame_w, height / frame_h)
        w, h = max(1, int(frame_w * scale)), max(1, int(frame_h * scale))
        x, y = (width - w) // 2, (height - h) // 2
        self.display_bounds = (x, y, w, h)
        photo = ImageTk.PhotoImage(Image.fromarray(self.current).resize(
            (w, h), Image.Resampling.BILINEAR))
        self.photo = photo
        self.canvas.delete("all")
        self.canvas.create_image(x, y, anchor="nw", image=photo)
        def draw(bounds, color, label):
            bx, by, bw, bh = bounds
            x0, y0 = x + bx * scale, y + by * scale
            x1, y1 = x0 + bw * scale, y0 + bh * scale
            self.canvas.create_rectangle(x0, y0, x1, y1, outline=color, width=2)
            self.canvas.create_text(x0 + 3, y0 + 4, anchor="nw", text=label, fill=color)
        if self.mode.get() in ("automated", "developer"):
            if self.method.get() in ("localized_hsv", "localized_hsv_legacy"):
                region = self.config["classifier"].get("region")
                if region is None and self.config.get("roi") is not None:
                    draw(self.config["roi"], "#4be1f0", "HSV CROP")
                elif (region is not None and region["shape"] == "rectangle"
                      and not region.get("margin_px")):
                    draw(region["bounds"], "#4be1f0", "HSV CROP")
            elif self.config.get("roi") is not None:
                draw(self.config["roi"], "#4be1f0",
                     "OBJECT DETECTION CROP" if self.method.get() == "auto_object_hsv" else "MODEL CROP")
        elif self.annotated_box is not None:
            draw(self.annotated_box, "#ffcc64", "ANNOTATION")
        if self.mode.get() == "developer" and self.current_revision is not None:
            result = self.latest_state.get("developer_result") or {}
            box = result.get("details", {}).get("bbox")
            if (box and result.get("preview_revision") == self.current_revision[0]
                    and not self.current_revision[1]):
                draw(box, "#70e572", "DETECTED OBJECT")
        if drag is not None and self.drawing is not None:
            ax, ay = self.drawing
            bx, by = drag
            draw([min(ax,bx), min(ay,by), abs(bx-ax), abs(by-ay)],
                 "#ffcc64" if self.mode.get() == "injectable" else "#4be1f0",
                 "ANNOTATION" if self.mode.get() == "injectable" else "CROP")

    def _renew_stream_lease(self):
        # A crashed/closed GUI stops renewing; runtime stops preview inference.
        if not self.production_active or self.production.layout.get() != "Classification stream":
            self._stream_lease_at = 0.0
            return
        import time
        now = time.monotonic()
        if now < self._stream_lease_at or (self._stream_lease_thread and self._stream_lease_thread.is_alive()):
            return
        self._stream_lease_at = now + 2.0
        def renew():
            try:
                request_control({"type": "classification_stream_lease"}, self.control_path, timeout=0.5)
            except (OSError, ValueError, TypeError):
                pass
        self._stream_lease_thread = threading.Thread(target=renew, daemon=True)
        self._stream_lease_thread.start()

    def _poll(self):
        self._receive_led_results()
        self._renew_stream_lease()
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            if state.get("boot_id") != self.latest_state.get("boot_id"):
                self.current_revision = None
                if self.latest_state:
                    self.live_signature = None
                    self._profile_error = None
                    self._set_dirty_status()
                if self.latest_state and self.manual_capture_id is not None:
                    self.manual_capture_id = None
                    self.manual_capture_status.set("Service restarted; image save unverified")
                    self.manual_capture_button.configure(state="normal")
            previous_developer = self.latest_state.get("developer_result")
            self.latest_state = state
            self.injection = state.get("injection", self.injection)
            import time
            age = max(0, time.time() - float(state.get("timestamp", 0)))
            service_package = state.get("package_dir")
            if service_package and service_package != str(Path(__file__).resolve().parent):
                self.connection_text.set("GUI / SERVICE RELEASE MISMATCH · restart GUI")
            else:
                self.connection_text.set(
                    f"SERVICE ONLINE · {age:.1f}s status age" if age < 5
                    else f"SERVICE STATE STALE · {age:.0f}s")
            if age >= 5 or not state.get("ready"):
                self.live_signature = None
                self._profile_error = None
                self._set_dirty_status()
            elif isinstance(state.get("active_profile_digest"), str):
                self.live_signature = state["active_profile_digest"]
                if (self._profile_error == "ACTIVE PROFILE UNVERIFIED" or
                        self.live_signature == self._signature(self.profile.draft)):
                    self._profile_error = None
                self._set_dirty_status()
            service_mode = self.injection.get("mode", "automated")
            if self.production_active and service_mode != "automated":
                self.exit_production()
            if age < 5 and self.mode.get() != service_mode:
                self.mode.set(service_mode)
                self._display_mode()
            self._show_led_state(state.get("led"))
            if self.mode.get() == "developer":
                result = state.get("developer_result") or {}
                if (age >= 5 or not state.get("ready") or
                        self.injection.get("mode") != "developer" or
                        time.time() - float(result.get("timestamp", 0)) > 5):
                    self.developer_text.set("Waiting for fresh preview classification…")
                elif result.get("error"):
                    self.developer_text.set("Preview failed: " + result["error"])
                else:
                    output = result["output"]
                    wire = repr(output) if result["protocol"] == "byte" else json.dumps(output)
                    detail = result.get("details", {}).get("reason", "")
                    self.developer_text.set(
                        f'Class {result["class_id"]} — {result["label"]} | '
                        f'score {result["score"]:.3f} | {result["latency_ms"]:.1f} ms\n'
                        f"Would send: {wire}" + (f"\n{detail}" if detail else ""))
            pending = self.injection.get("pending") or {}
            new_id = pending.get("id")
            if new_id != self.pending_id:
                self.annotated_box = None
                self.pending_id = new_id
                if self.mode.get() == "injectable":
                    self._display_mode()
            if state.get("result_number") != self.last_result_number:
                self.last_result_number = state.get("result_number")
                result = state.get("last_result")
                if result:
                    self.result_text.set(f'Last result: {result["class_id"]} — {result["label"]} '
                                         f'({result.get("latency_ms", 0):.1f} ms)')
            self._show_queue()
            fixed = self.injection.get("fixed_class")
            self.fixed_enabled.set(fixed is not None)
            self.fixed_status.set(f"Active class {fixed}; queue paused" if fixed is not None
                                  else "Fixed class inactive")
            self.continuous_enabled.set(self.injection.get("continuous_enabled", False))
            annotation_enabled = self.injection.get("annotation_enabled", False)
            if annotation_enabled != self.annotation_enabled.get():
                self.annotation_enabled.set(annotation_enabled)
                self._annotation_controls()
            self.trust_injected_labels.set(self.injection.get("trust_injected_labels", False))
            stats = self.injection.get("capture_stats", {})
            self._show_manual_capture(stats)
            raw_stats = stats.get("continuous", {})
            ann_stats = stats.get("annotation", {})
            self.annotation_status.set(
                f"Training: {ann_stats.get('saved', 0)} saved "
                f"({ann_stats.get('trainable', 0)} trainable / {ann_stats.get('pending', 0)} pending), "
                f"{ann_stats.get('failed', 0)} failed / {ann_stats.get('dropped', 0)} dropped\n"
                f"Destination: {self.injection.get('annotation_directory', '')}\n"
                f"Active group: {self.injection.get('capture_group') or 'none'}"
                + (f"\nLast image: {ann_stats['last_path']}" if ann_stats.get("last_path") else "")
                + (f"\nError: {ann_stats['error']}" if ann_stats.get("error") else ""))
            self.capture_status.set(
                f"Raw: {raw_stats.get('saved', 0)} saved / {raw_stats.get('dropped', 0)} dropped / "
                f"{raw_stats.get('failed', 0)} failed\n"
                f"Training: {ann_stats.get('saved', 0)} saved / {ann_stats.get('dropped', 0)} dropped / "
                f"{ann_stats.get('failed', 0)} failed"
                + ("\n" + (raw_stats.get("error") or ann_stats.get("error"))
                   if raw_stats.get("error") or ann_stats.get("error") else ""))
            src = self.pending_stream if new_id else self.stream
            frame = src.read_rgb()
            revision = (src.frame_revision, bool(new_id))
            if frame is None or age >= 5 or not state.get("ready"):
                if self.current is not None:
                    self.current = self.current_revision = None
                    self.annotated_box = None
                    if not self.production_active:
                        self._render()
            elif (revision != self.current_revision or
                  (self.mode.get() == "developer" and
                   previous_developer != state.get("developer_result"))):
                self.current = frame
                self.current_revision = revision
                if not self.production_active:
                    self._render()
            if self.production_active:
                self.production.update_state(state, frame, revision, fresh=age < 5 and state.get("ready"))
            if not state.get("ready"):
                self.status.set("Classifier service not ready: " + state.get("error", ""))
        except (OSError, ValueError, KeyError):
            if self.current is not None:
                self.current = self.current_revision = None
                self.annotated_box = None
                if not self.production_active:
                    self._render()
            if self.live_signature is not None:
                self.live_signature = None
                self._set_dirty_status()
            if self.manual_capture_id is not None:
                self.manual_capture_status.set("Service unavailable; image save unverified")
            self.connection_text.set("SERVICE STATE UNAVAILABLE · check running release")
            self.developer_text.set("Preview unavailable · check service")
            if self.production_active:
                self.production.update_state(self.latest_state, None, None, fresh=False)
        self.root.after(33, self._poll)

    def train(self):
        try:
            if self.training_process is not None and self.training_process.poll() is None:
                raise ValueError("training already running")
            folds = int(self.cv_folds.get())
            if folds < 3:
                raise ValueError("at least 3 cross-validation folds required")
            directory, output = self.train_dir.get(), self.output_dir.get()
            target = Path(output).expanduser()
            if target.exists() and any(target.iterdir()):
                raise ValueError("choose a new or empty training output directory")
            args = [sys.executable, "-m", "small_item_classifier.train_dataset",
                    directory, "--output", output, "--engine", self.engine.get(),
                    "--cv-folds", str(folds), "--epochs", self.epochs.get(),
                    "--trees", self.trees.get(), "--features", self.features.get(),
                    "--threshold", self.confidence.get()]
            if self.engine.get() == "mobilenet" and self.pretrained.get():
                args.append("--pretrained")
                if self.freeze_features.get():
                    args.append("--freeze-features")
            if self.engine.get() in ("cnn", "mobilenet") and self.augment.get():
                args.append("--augment")
            crop = self.config.get("roi")
            if crop is not None:
                args += ["--crop", ",".join(str(x) for x in crop)]
            process = subprocess.Popen(args, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True)
            self.training_process = process
            self.status.set(f"Training started (PID {process.pid})")
            def observe():
                log = process.communicate()[0] or ""
                def complete():
                    try:
                        directory = Path(output).expanduser()
                        directory.mkdir(parents=True, exist_ok=True)
                        (directory / "training.log").write_text(log, encoding="utf-8")
                        if process.returncode:
                            self.status.set(f"Training failed: {log[-400:]}")
                            return
                        report = json.loads((directory / "metrics.json").read_text())
                        artifact = "model.onnx" if report["engine"] in ("cnn", "mobilenet") else "model.json"
                        self.model_path.set(str((directory / artifact).resolve()))
                        metrics = report["deployed_holdout"]
                        self.status.set(
                            f"Training complete: wrong {metrics['wrong']}/{metrics['count']}, "
                            f"rejected {metrics['rejected']}/{metrics['count']}. "
                            "Review metrics.json; stage model explicitly.")
                    except (OSError, ValueError, KeyError) as exc:
                        self.status.set(f"Could not read training result: {exc}")
                self.root.after(0, complete)
            threading.Thread(target=observe, daemon=True).start()
        except (OSError, ValueError) as exc:
            self.status.set(f"Cannot train model: {exc}")

    def use_model(self):
        try:
            path = Path(self.model_path.get()).expanduser().resolve()
            if not path.is_file():
                raise ValueError("trained model artifact does not exist")
            backend = "onnx" if path.suffix.lower() == ".onnx" else "classical"
            from .color_profile import load_profile as load_training_profile
            evidence = path.parent / "profile.json"
            if not evidence.is_file():
                raise ValueError("trained model requires adjacent profile.json with crop provenance")
            trained = load_training_profile(evidence)
            declared = trained.get("method", {})
            if declared.get("backend") != backend or Path(declared["model"]).name != path.name:
                raise ValueError("model does not match adjacent trained profile")
            if trained["region"]["bounds"] != self.config.get("roi"):
                raise ValueError("training crop differs from staged crop; retrain using this crop")
            from .model_integrity import verify_model_digest
            verify_model_digest(path, declared.get("model_sha256"))
            reference = trained["region"]["reference_size"]
            if self.current is not None and reference != [self.current.shape[1], self.current.shape[0]]:
                raise ValueError("training reference frame differs from live camera")
            c = self.config["classifier"]
            c["backend"], c["model"] = backend, str(path)
            if "model_sha256" in declared:
                c["model_sha256"] = declared["model_sha256"]
                c["model_reference_size"] = deepcopy(reference)
            else:
                c.pop("model_sha256", None)
                c.pop("model_reference_size", None)
            c["classes"] = deepcopy(sorted(trained["colors"], key=lambda x: x["id"]))
            c["threshold"] = float(self.confidence.get())
            c["region"] = None
            self.method.set(backend)
            self.profile.draft["model_training_roi"] = deepcopy(self.config.get("roi"))
            self.profile.draft["color_sort"] = None
            self._method_panel()
            self._changed()
        except (OSError, ValueError) as exc:
            self.status.set(f"Model selection failed: {exc}")

    def close(self):
        if self.led_job is not None:
            self.root.after_cancel(self.led_job)
        # Daemon worker owns no camera/serial/SPI. Service remains running.
        self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config")
    parser.add_argument("--snapshot", default=DEFAULT_PREVIEW)
    parser.add_argument("--state", default=DEFAULT_STATE)
    parser.add_argument("--control", default=DEFAULT_SOCKET)
    args = parser.parse_args(argv)
    root = tk.Tk()
    OperatorApp(root, config_path=args.config, snapshot=args.snapshot,
                state=args.state, control=args.control)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

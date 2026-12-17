"""Operator-labeled collection tab and image bounding-box annotation window.

Collection does not run model inference, change MCU pins, or own a camera.
It borrows a COPY of the desktop preview. UART bench-mode C requests are
answered UNKNOWN/reject immediately, then exposed for human labeling; the
controller must have physical motor outputs disabled during dataset collection.
"""
from datetime import datetime, timezone
from pathlib import Path
import uuid

from .color_profile import validate_profile
from .training_data import DatasetStore, profile_hash, suggest_bbox, validate_bbox


def _new_object_id():
    return "object-" + uuid.uuid4().hex[:12]


class TrainingWorkspace:
    def __init__(self, app, tab):
        from tkinter import ttk
        self.app = app
        tk = app.tk
        self.active = False
        self.pending_request = False
        self.tab = tab
        self.store = None
        self.window = None
        self.dataset_path = tk.StringVar(value=str(Path.home() / "classifier-datasets" / "run-01"))
        self.profile_name = tk.StringVar(value="No collection profile")
        self.status = tk.StringVar(value="Choose a production profile and dataset directory.")
        self.object_id = tk.StringVar(value=_new_object_id())
        self.session_id = "session-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        self.selected_class = tk.StringVar()
        self.engine = tk.StringVar(value="forest")
        self.pretrained = tk.BooleanVar(value=False)
        self.motors_disabled = tk.BooleanVar(value=False)
        self.cv_folds = tk.StringVar(value="3")
        self.output_path = tk.StringVar(value=str(
            Path.home() / "classifier-models" / "model-01"))
        self.training_process = None
        self.class_map = {}

        # Right-hand tabs are narrow, especially over xrdp. Scroll the long
        # collection+training workflow rather than clipping export controls.
        viewport = tk.Canvas(tab, highlightthickness=0, borderwidth=0)
        scrollbar = ttk.Scrollbar(tab, orient="vertical", command=viewport.yview)
        viewport.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side="right", fill="y")
        viewport.pack(side="left", fill="both", expand=True)
        panel = ttk.Frame(viewport, padding=(0, 0, 8, 10))
        panel_id = viewport.create_window((0, 0), window=panel, anchor="nw")
        panel.bind("<Configure>", lambda _:
                   viewport.configure(scrollregion=viewport.bbox("all")))
        viewport.bind("<Configure>", lambda event:
                      viewport.itemconfigure(panel_id, width=event.width))

        ttk.Label(panel, text="Guided training data collection",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(0, 7))
        ttk.Label(panel, text=(
            "Human-labeled samples tied to a production profile. Live inference "
            "is suspended while collecting. Use a live camera and draw/verify "
            "the actual object box before each save."
        ), wraplength=310).pack(anchor="w", pady=(0, 12))
        ttk.Checkbutton(panel, text="ESP32 motor outputs physically/firmware disabled",
                        variable=self.motors_disabled).pack(anchor="w", pady=(0, 8))
        ttk.Label(panel, text="Dataset folder").pack(anchor="w")
        ttk.Entry(panel, textvariable=self.dataset_path).pack(fill="x", pady=3)
        ttk.Button(panel, text="Choose dataset folder…",
                   command=self.choose_directory).pack(fill="x", pady=(0, 9))
        ttk.Label(panel, textvariable=self.profile_name, wraplength=310).pack(anchor="w")
        self.arm_button = ttk.Button(panel, text="Start collection mode",
                                      command=self.toggle)
        self.arm_button.pack(fill="x", pady=(7, 10))
        ttk.Label(panel, text="Ground-truth category").pack(anchor="w")
        self.class_menu = ttk.Combobox(panel, textvariable=self.selected_class,
                                        state="readonly")
        self.class_menu.pack(fill="x", pady=(2, 9))
        ttk.Label(panel, text="Physical object ID (keep for multiple photos of SAME item)").pack(
            anchor="w")
        ttk.Entry(panel, textvariable=self.object_id).pack(fill="x", pady=3)
        ttk.Button(panel, text="Next physical object — new ID",
                   command=lambda: self.object_id.set(_new_object_id())).pack(
                       fill="x", pady=(1, 9))
        ttk.Button(panel, text="Capture after selecting class / annotate",
                   command=lambda: self.capture("operator")).pack(fill="x", pady=5)
        ttk.Separator(panel).pack(fill="x", pady=(12, 8))
        ttk.Label(panel, text="Train and export a model",
                  font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        ttk.Label(panel, text="Engine").pack(anchor="w", pady=(7, 2))
        ttk.Combobox(panel, textvariable=self.engine, state="readonly",
                     values=("forest", "tree", "logistic", "cnn", "mobilenet")).pack(fill="x")
        ttk.Checkbutton(panel, text="Use pretrained MobileNet weights (downloads)",
                        variable=self.pretrained).pack(anchor="w", pady=4)
        ttk.Label(panel, text="Independent CV folds (minimum 3)").pack(
            anchor="w", pady=(7, 2))
        ttk.Entry(panel, textvariable=self.cv_folds).pack(fill="x")
        ttk.Label(panel, text="Model output directory").pack(anchor="w", pady=(7, 2))
        ttk.Entry(panel, textvariable=self.output_path).pack(fill="x")
        ttk.Button(panel, text="Run training + validation + export",
                   command=self.train_model).pack(fill="x", pady=(8, 4))
        ttk.Label(panel, textvariable=self.status, wraplength=310).pack(anchor="w", pady=8)
        ttk.Label(panel, text=(
            "UART: connect Pi UART test in the other tab. In collection mode, "
            "incoming C records a capture request and replies 0 immediately; "
            "the label is entered by the operator. Class 0 must NEVER drive "
            "a physical sorting actuator during collection. Disable motors "
            "in ESP32 firmware before connecting. Stop the headless Pi service "
            "to avoid serial/camera contention."
        ), wraplength=310).pack(anchor="w", pady=(12, 0))

    def choose_directory(self):
        path = self.app.filedialog.askdirectory(parent=self.app.root)
        if path:
            self.dataset_path.set(path)

    def toggle(self):
        if self.active:
            if self.window is not None and self.window.winfo_exists():
                self.window.close()
            self.active = False
            self.pending_request = False
            self.store = None
            self.arm_button.configure(text="Start collection mode")
            self.status.set("Collection stopped; manual inference remains off.")
            return
        try:
            if self.app.pi_peer is not None and not self.motors_disabled.get():
                raise ValueError("confirm ESP32 motors disabled before collecting over UART")
            profile = self.app.profile_workspace.draft
            if profile is None:
                raise ValueError("create/import a production profile in Profiles first")
            profile = validate_profile(profile)
            active = self.app.sort_profile
            if active is None or profile_hash(active) != profile_hash(profile):
                raise ValueError(
                    "Apply the staged production profile and lighting before collecting")
            self.store = DatasetStore(self.dataset_path.get(), profile)
            self.class_map = {
                f"{c['id']} — {c['label']}": c["id"] for c in profile["colors"]
            }
            names = list(self.class_map)
            self.class_menu.configure(values=names)
            if self.selected_class.get() not in self.class_map:
                self.selected_class.set(names[0])
            self.profile_name.set(f"Dataset locked to: {profile['name']}")
            self.active = True
            self.arm_button.configure(text="Stop collection mode")
            self.app.live.set(False)
            self.app.change_live()
            self.status.set(
                "Armed. Select a real category, position one object and capture. "
                "ESP32 C requests will open the annotation dialog.")
        except (OSError, ValueError, TypeError) as exc:
            self.status.set(f"Collection cannot start: {exc}")

    def capture(self, trigger):
        if not self.active or self.store is None:
            self.status.set("Start collection mode first.")
            return
        if self.window is not None and self.window.winfo_exists():
            self.status.set("Complete or discard the previous annotation first.")
            self.window.lift()
            return
        frame = self.app.current_frame()
        if frame is None:
            self.status.set("No fresh frame from an active source; capture skipped.")
            return
        try:
            profile = self.store.profile
            if [frame.shape[1], frame.shape[0]] != profile["region"]["reference_size"]:
                raise ValueError("frame size differs from dataset profile reference")
            selected = self.class_map[self.selected_class.get()]
            if trigger == "operator" and self.pending_request:
                trigger = "esp32_request"
            self.window = AnnotationWindow(
                self, frame.copy(), selected, self.object_id.get().strip(), trigger)
            self.pending_request = False
            self.status.set(f"{trigger}: frame captured after class selection; review box and save.")
        except (ValueError, KeyError, TypeError) as exc:
            self.status.set(f"Capture not accepted: {exc}")

    def train_model(self):
        """Launch training as an isolated process, never blocking Tk or camera I/O."""
        import subprocess
        import sys
        import threading

        if self.active:
            self.status.set("Stop collection before training so dataset files are stable.")
            return
        if self.training_process is not None and self.training_process.poll() is None:
            self.status.set("A training process is already running.")
            return
        try:
            folds = int(self.cv_folds.get())
            if folds < 3:
                raise ValueError("at least three cross-validation folds required")
            command = [
                sys.executable, "-m", "small_item_classifier.train_dataset",
                self.dataset_path.get(), "--output", self.output_path.get(),
                "--engine", self.engine.get(), "--cv-folds", str(folds),
            ]
            if self.engine.get() == "mobilenet" and self.pretrained.get():
                command.append("--pretrained")
            self.training_process = subprocess.Popen(
                command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True)
            self.status.set(
                f"Training {self.engine.get()} (PID {self.training_process.pid}). "
                "The GUI stays responsive; check output directory for artifacts.")
            process = self.training_process
            output_directory = Path(self.output_path.get()).expanduser()
            def observe():
                stdout, _ = process.communicate()
                output_directory.mkdir(parents=True, exist_ok=True)
                log = output_directory / "training.log"
                log.write_text(stdout or "", encoding="utf-8")
                message = ("Training finished. See metrics.json and profile.json."
                           if process.returncode == 0 else
                           f"Training failed (exit {process.returncode}): "
                           + (stdout or "")[-350:])
                self.app.root.after(0, lambda: self.status.set(message))
            threading.Thread(target=observe, daemon=True,
                             name="classifier-training-report").start()
        except (ValueError, OSError) as exc:
            self.status.set(f"Could not start training: {exc}")

    def on_uart_request(self):
        """Prompt for human category FIRST; actual frame captured on button press."""
        if self.active:
            if self.pending_request:
                self.status.set(
                    "Another C arrived while a label is pending; ignored duplicate. "
                    "Select ground truth and press Capture.")
                return
            self.pending_request = True
            self.tab.master.select(self.tab)
            self.status.set(
                "ESP32 requested classification. Select the REAL class, "
                "keep the object stationary, then press Capture after selecting class. "
                "The motor-disabled MCU has already received code 0.")

    def save_capture(self, frame, class_id, object_id, bbox, trigger, source):
        try:
            record = self.store.capture(
                frame, class_id, object_id, bbox=bbox,
                annotation_source=source, trigger=trigger,
                session_id=self.session_id,
                camera_settings=self.app.config["camera"])
            self.object_id.set(object_id)
            self.status.set(
                f"Saved {record['sample_id'][:10]}: {record['label']} "
                f"(object {object_id}). Capture another angle or choose Next physical object.")
            return True
        except (ValueError, OSError, TypeError) as exc:
            self.status.set(f"Sample NOT saved: {exc}")
            return False


class AnnotationWindow:
    def __init__(self, workspace, frame, selected, object_id, trigger):
        from tkinter import ttk
        self.workspace = workspace
        self.app = workspace.app
        self.frame = frame
        self.trigger = trigger
        self.source = "hsv_suggestion"
        self.bbox = suggest_bbox(frame, workspace.store.profile)
        self.drag = None
        self.geometry = None
        self.photo = None
        tk = self.app.tk
        self.class_choice = tk.StringVar(value=next(
            key for key, val in workspace.class_map.items() if val == selected))
        self.object_id = tk.StringVar(value=object_id)
        self.status = tk.StringVar(
            value="Review HSV suggestion or drag a tight box around the object."
            if self.bbox else "No automatic object detected. Drag a box around it.")
        self.window = tk.Toplevel(self.app.root)
        self.window.title("Training capture — verify label and object annotation")
        self.window.geometry("980x730")
        self.window.transient(self.app.root)
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        left = ttk.Frame(self.window, padding=10)
        left.pack(side="left", fill="both", expand=True)
        right = ttk.Frame(self.window, padding=12, width=245)
        right.pack(side="right", fill="y")
        self.canvas = tk.Canvas(left, bg="#17202b", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self.draw())
        self.canvas.bind("<ButtonPress-1>", self.begin)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.end)
        ttk.Label(right, text="Human ground-truth label",
                  font=("TkDefaultFont", 11, "bold"), wraplength=220).pack(anchor="w")
        ttk.Combobox(right, state="readonly", textvariable=self.class_choice,
                     values=list(workspace.class_map)).pack(fill="x", pady=(4, 14))
        ttk.Label(right, text="Physical object ID").pack(anchor="w")
        ttk.Entry(right, textvariable=self.object_id).pack(fill="x", pady=(4, 12))
        ttk.Label(right, text="Bounding-box annotation").pack(anchor="w")
        ttk.Button(right, text="Recompute HSV suggestion",
                   command=self.suggest).pack(fill="x", pady=4)
        ttk.Label(right, text=(
            "Drag on the frozen image to mark the actual object, not the "
            "search ROI. The saved PNG remains unmarked; overlays are separate."
        ), wraplength=220).pack(anchor="w", pady=(5, 14))
        ttk.Button(right, text="Verify and save sample",
                   command=self.save).pack(fill="x", pady=(4, 8))
        ttk.Button(right, text="Discard capture",
                   command=self.close).pack(fill="x")
        ttk.Label(right, textvariable=self.status, wraplength=220).pack(
            anchor="w", pady=(12, 0))
        self.draw()

    def coords(self, event):
        if self.geometry is None:
            return None
        ox, oy, scale, w, h = self.geometry
        if not (ox <= event.x < ox + w*scale and oy <= event.y < oy+h*scale):
            return None
        return (max(0, min(w-1, int((event.x-ox)/scale))),
                max(0, min(h-1, int((event.y-oy)/scale))))

    def begin(self, event):
        self.drag = self.coords(event)

    def move(self, event):
        if self.drag is not None:
            point = self.coords(event)
            if point is not None:
                self._draw_preview(self.drag, point)

    def end(self, event):
        if self.drag is None:
            return
        point = self.coords(event)
        start, self.drag = self.drag, None
        if point is None:
            self.draw()
            return
        x0, y0 = start
        x1, y1 = point
        candidate = [min(x0,x1), min(y0,y1), abs(x1-x0)+1, abs(y1-y0)+1]
        try:
            self.bbox = validate_bbox(candidate, self.frame.shape[1], self.frame.shape[0])
            self.source = "operator_box"
            self.status.set("Manual box set. Confirm class and save.")
        except ValueError as exc:
            self.status.set(str(exc))
        self.draw()

    def suggest(self):
        self.bbox = suggest_bbox(self.frame, self.workspace.store.profile)
        self.source = "hsv_suggestion"
        self.status.set("Review this suggestion before saving." if self.bbox
                        else "No HSV foreground; draw a manual box.")
        self.draw()

    def _draw_preview(self, start, point):
        self.draw()
        ox, oy, scale, _, _ = self.geometry
        self.canvas.create_rectangle(
            ox + start[0]*scale, oy + start[1]*scale,
            ox + point[0]*scale, oy + point[1]*scale,
            outline="#60a5fa", width=2, dash=(4, 3))

    def draw(self):
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        if cw < 5 or ch < 5:
            return
        h, w = self.frame.shape[:2]
        scale = min(cw/w, ch/h)
        dw, dh = max(1, int(scale*w)), max(1, int(scale*h))
        ox, oy = (cw-dw)//2, (ch-dh)//2
        image = self.app.Image.fromarray(self.frame).resize(
            (dw, dh), self.app.Image.Resampling.BILINEAR)
        self.photo = self.app.ImageTk.PhotoImage(image)
        self.canvas.delete("all")
        self.canvas.create_image(ox, oy, image=self.photo, anchor="nw")
        self.geometry = (ox, oy, scale, w, h)
        if self.bbox:
            x, y, bw, bh = self.bbox
            self.canvas.create_rectangle(
                ox+x*scale, oy+y*scale,
                ox+(x+bw)*scale, oy+(y+bh)*scale,
                outline="#facc15", width=3)
            self.canvas.create_text(ox+x*scale, oy+y*scale-9,
                                    text="Object annotation", anchor="sw",
                                    fill="#facc15")

    def save(self):
        if self.bbox is None:
            self.status.set("Draw a valid object bounding box first.")
            return
        try:
            class_id = self.workspace.class_map[self.class_choice.get()]
        except KeyError:
            self.status.set("Select a ground-truth category.")
            return
        if self.workspace.save_capture(
                self.frame, class_id, self.object_id.get().strip(),
                self.bbox, self.trigger, self.source):
            self.close()

    def close(self):
        self.workspace.window = None
        self.window.destroy()

    def winfo_exists(self):
        return bool(self.window.winfo_exists())

    def lift(self):
        self.window.lift()

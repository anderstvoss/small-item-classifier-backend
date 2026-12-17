"""Camera-backed Tk editor for color-and-crop classification profiles.

Uses the actual latest RGB frame as a reference image. Canvas annotations are
in image pixel coordinates; validation tests a fresh frame with the production
HSV classifier, with no fabricated image when a capture is unavailable.
"""
from copy import deepcopy
import cv2
import numpy as np

from .color_profile import (
    THRESHOLD_FIELDS, config_from_profile, default_profile, destination,
    load_profile, region_mask, save_profile, classify_current_frame, validate_profile,
)
from .desktop_core import DesktopProcessor


THRESHOLD_LABELS = {
    "min_saturation": "Minimum saturation (0–255)",
    "min_value": "Minimum brightness (0–255)",
    "min_area": "Minimum object area (px)",
    "max_area_fraction": "Maximum region occupied (0–1)",
    "min_concentration": "Hue concentration (0–1)",
    "max_hue_distance": "Default hue tolerance (0–90)",
    "min_dominance_ratio": "Multiple-object dominance (>=1)",
    "open_kernel": "Opening kernel (odd)",
    "close_kernel": "Closing kernel (odd)",
    "max_center_distance_fraction": "Maximum center offset (0–1)",
    "distance_weight": "Center preference weight",
}
def parse_rgb(raw: str) -> list[int]:
    """Parse RGB color for all 12 WS2812B pixels, as R,G,B decimal values."""
    values = [x.strip() for x in raw.split(",")]
    if len(values) != 3 or any(not x.isdecimal() for x in values):
        raise ValueError("Lighting RGB must be three decimal integers: R,G,B")
    rgb = [int(x) for x in values]
    if any(x > 255 for x in rgb):
        raise ValueError("Lighting RGB channels must be 0–255")
    return rgb


INTEGER_THRESHOLDS = {
    "min_saturation", "min_value", "min_area", "open_kernel", "close_kernel",
}


class ColorProfileDialog:
    """Non-blocking modal editor; parent GUI keeps receiving camera frames."""

    def __init__(self, parent, frame_getter, config, profile, on_apply, on_save=None):
        import tkinter as tk
        from tkinter import filedialog, messagebox, simpledialog, ttk
        from PIL import Image, ImageTk

        self.tk, self.ttk = tk, ttk
        self.filedialog, self.messagebox, self.simpledialog = (
            filedialog, messagebox, simpledialog)
        self.Image, self.ImageTk = Image, ImageTk
        self.frame_getter, self.on_apply = frame_getter, on_apply
        self.on_save = on_save
        self.base_config = deepcopy(config)
        self.reference = frame_getter()
        if self.reference is not None:
            self.reference = self.reference.copy()
        size = ((self.reference.shape[1], self.reference.shape[0])
                if self.reference is not None else
                (int(config["camera"]["width"]), int(config["camera"]["height"])))
        self.profile = deepcopy(profile) if profile is not None else default_profile(config, size)
        self.profile = validate_profile(self.profile)
        # Backward-compatible PR15 profiles inherit the machine's lighting.
        self.profile.setdefault("lighting", deepcopy(config["lighting"]))
        self.test_result = None
        self.sample_mode = False
        self.center_mode = False
        self.start_point = None
        self.preview_end = None
        self.canvas_geometry = None
        self.photo = None

        self.window = tk.Toplevel(parent)
        self.window.title("Color sorting — crop, bins and lighting")
        self.window.geometry("1360x850")
        self.window.minsize(1030, 700)
        self.window.transient(parent)
        self.window.protocol("WM_DELETE_WINDOW", self.close)

        self.name_var = tk.StringVar(value=self.profile["name"])
        self.shape_var = tk.StringVar(value=self.profile["region"]["shape"])
        self.margin_var = tk.StringVar(value=str(self.profile["region"].get("margin_px", 0)))
        self.center_vars = [
            tk.StringVar(value=str(v)) for v in self.profile["thresholds"]["expected_center"]
        ]
        self.threshold_vars = {
            key: tk.StringVar(value=str(self.profile["thresholds"][key]))
            for key in THRESHOLD_FIELDS
        }
        method = self.profile.get("method", {"backend": "localized_hsv"})
        self.method_var = tk.StringVar(value=method["backend"])
        self.model_var = tk.StringVar(value=method.get("model", ""))
        self.confidence_var = tk.StringVar(
            value=str(method.get("confidence_threshold", 0.7)))
        self.route_var = tk.StringVar()
        light = self.profile["lighting"]
        self.light_enabled = tk.BooleanVar(value=light["enabled"])
        self.light_rgb = tk.StringVar(value=",".join(map(str, light["rgb"])))
        self.light_settle = tk.StringVar(value=str(light["settle_ms"]))
        self.status_var = tk.StringVar(
            value="Captured reference frame" if self.reference is not None
            else "No current image. Open a camera/image/video in the main window, then Capture.")
        self.test_var = tk.StringVar(value="Validate/Test requires a current image.")
        for variable in (self.name_var, self.shape_var, self.margin_var,
                         *self.center_vars, *self.threshold_vars.values(), self.light_enabled,
                         self.light_rgb, self.light_settle,
                         self.method_var, self.model_var, self.confidence_var):
            variable.trace_add("write", lambda *_: self.invalidate_test())

        head = ttk.Frame(self.window, padding=9)
        head.pack(fill="x")
        ttk.Label(head, text="Profile name").pack(side="left")
        ttk.Entry(head, textvariable=self.name_var, width=26).pack(side="left", padx=7)
        ttk.Button(head, text="Capture current frame", command=self.capture).pack(
            side="left", padx=4)
        ttk.Button(head, text="Load JSON…", command=self.load_json).pack(side="left", padx=4)
        ttk.Button(head, text="Save JSON…", command=self.save_json).pack(side="left", padx=4)

        pane = ttk.Panedwindow(self.window, orient="horizontal")
        pane.pack(fill="both", expand=True, padx=10, pady=5)
        left = ttk.Frame(pane)
        right = ttk.Frame(pane)
        pane.add(left, weight=5)
        pane.add(right, weight=3)

        self.canvas = tk.Canvas(left, bg="#17202b", highlightthickness=0, height=580)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Button-1>", self.press)
        self.canvas.bind("<B1-Motion>", self.move)
        self.canvas.bind("<ButtonRelease-1>", self.release)
        self.canvas.bind("<Double-Button-1>", self.finish_polygon)
        self.canvas.bind("<Button-3>", self.undo_polygon)
        self.canvas.bind("<Configure>", lambda _: self.redraw())
        for center_var in self.center_vars:
            center_var.trace_add("write", lambda *_: self.redraw())
        ttk.Label(left, text=(
            "Rectangle/ellipse: drag to draw • Polygon: click vertices, double-click to finish, "
            "right-click to undo • Pick center or hue: click an image pixel"
        ), wraplength=780).pack(fill="x", pady=5)
        ttk.Label(left, textvariable=self.test_var, wraplength=780,
                  font=("TkDefaultFont", 11, "bold")).pack(fill="x", pady=4)
        ttk.Label(left, textvariable=self.status_var, wraplength=780).pack(fill="x")

        notebook = ttk.Notebook(right)
        notebook.pack(fill="both", expand=True)
        crop_tab = ttk.Frame(notebook, padding=10)
        routing_tab = ttk.Frame(notebook, padding=10)
        lighting_tab = ttk.Frame(notebook, padding=10)
        notebook.add(crop_tab, text="Crop & thresholds")
        notebook.add(routing_tab, text="Colors & bins")
        notebook.add(lighting_tab, text="Lighting")

        ttk.Label(crop_tab, text="Classification method").pack(anchor="w")
        ttk.Combobox(crop_tab, textvariable=self.method_var, state="readonly",
                     values=("localized_hsv", "onnx", "classical")).pack(fill="x", pady=(2, 7))
        self.onnx_frame = ttk.Frame(crop_tab)
        ttk.Label(self.onnx_frame, text="Model artifact path (.onnx or .json on Pi)").pack(anchor="w")
        ttk.Entry(self.onnx_frame, textvariable=self.model_var).pack(fill="x", pady=3)
        ttk.Label(self.onnx_frame, text="Minimum softmax confidence (0–1)").pack(anchor="w")
        ttk.Entry(self.onnx_frame, textvariable=self.confidence_var).pack(fill="x", pady=3)
        ttk.Label(self.onnx_frame, text=(
            "Model class order must match the profile. Models require a rectangular "
            "unexpanded crop. HSV thresholds and hues are unused for model inference."
        ), wraplength=325).pack(fill="x", pady=4)
        self.method_var.trace_add("write", lambda *_: self.method_changed())
        self.method_changed()
        ttk.Separator(crop_tab).pack(fill="x", pady=7)
        ttk.Label(crop_tab, text="Geometry (based on current frame)").pack(anchor="w")
        ttk.Combobox(crop_tab, state="readonly", textvariable=self.shape_var,
                     values=("rectangle", "ellipse", "polygon")).pack(fill="x", pady=5)
        self.shape_var.trace_add("write", lambda *_: self.shape_changed())
        geometry_actions = ttk.Frame(crop_tab)
        geometry_actions.pack(fill="x")
        ttk.Button(geometry_actions, text="Full frame", command=self.full_frame).pack(
            side="left", padx=2)
        ttk.Button(geometry_actions, text="New polygon", command=self.new_polygon).pack(
            side="left", padx=2)
        ttk.Button(geometry_actions, text="Undo polygon point", command=self.undo_polygon).pack(
            side="left", padx=2)
        row = ttk.Frame(crop_tab)
        row.pack(fill="x", pady=(10, 4))
        ttk.Label(row, text="Crop fuzz / expansion margin (px)").pack(side="left")
        ttk.Entry(row, textvariable=self.margin_var, width=8).pack(side="right")
        center_row = ttk.Frame(crop_tab)
        center_row.pack(fill="x", pady=(8, 4))
        ttk.Label(center_row, text="Expected center (normalized x, y)").pack(side="left")
        for center_var in self.center_vars:
            ttk.Entry(center_row, width=5, textvariable=center_var).pack(
                side="left", padx=3)
        ttk.Button(crop_tab, text="Pick expected center on image",
                   command=self.pick_center).pack(fill="x", pady=2)
        ttk.Separator(crop_tab).pack(fill="x", pady=8)
        ttk.Label(crop_tab, text="HSV segmentation and object rejection").pack(anchor="w")
        for key in THRESHOLD_FIELDS:
            row = ttk.Frame(crop_tab)
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=THRESHOLD_LABELS[key]).pack(side="left")
            ttk.Entry(row, textvariable=self.threshold_vars[key], width=9).pack(side="right")
        ttk.Label(crop_tab, text=(
            "Margin expands the drawn mask, not just the bounding rectangle. "
            "HSV uses OpenCV hue 0–179; gray/black objects are not supported."
        ), wraplength=340).pack(fill="x", pady=12)

        ttk.Label(routing_tab, text="Classes and UART output codes (0 reserved)").pack(anchor="w")
        ttk.Label(routing_tab, text=(
            "Output code = class ID on the Pi UART. Byte UART supports 1–9; "
            "JSON UART supports positive IDs. Class order is the ONNX output order."
        ), wraplength=330).pack(anchor="w", pady=(2, 6))
        self.color_table = ttk.Treeview(
            routing_tab, show="headings", height=8,
            columns=("id", "label", "hue", "tolerance", "destination"))
        for col, width in (("id", 70), ("label", 100), ("hue", 48),
                           ("tolerance", 67), ("destination", 115)):
            self.color_table.heading(col, text="Output code" if col == "id" else col)
            self.color_table.column(col, width=width, stretch=True)
        self.color_table.pack(fill="both", expand=True, pady=5)
        self.color_table.bind("<<TreeviewSelect>>", lambda _: self.select_color())
        self.color_table.bind("<Double-Button-1>", lambda _: self.edit_color())
        buttons = ttk.Frame(routing_tab)
        buttons.pack(fill="x", pady=3)
        ttk.Button(buttons, text="Add color", command=self.add_color).pack(side="left", padx=2)
        ttk.Button(buttons, text="Edit color", command=self.edit_color).pack(side="left", padx=2)
        ttk.Button(buttons, text="Remove", command=self.remove_color).pack(side="left", padx=2)
        ttk.Button(buttons, text="Pick hue", command=self.pick_hue).pack(side="left", padx=2)

        dest_row = ttk.Frame(routing_tab)
        dest_row.pack(fill="x", pady=5)
        ttk.Label(dest_row, text="Selected color goes to:").pack(side="left")
        self.destination_box = ttk.Combobox(
            dest_row, state="readonly", textvariable=self.route_var, width=22)
        self.destination_box.pack(side="left", fill="x", expand=True, padx=5)
        self.destination_box.bind("<<ComboboxSelected>>", lambda _: self.assign_route())

        ttk.Separator(routing_tab).pack(fill="x", pady=10)
        ttk.Label(routing_tab, text="Physical/logical destinations (0 = reject)").pack(
            anchor="w")
        self.bin_table = ttk.Treeview(routing_tab, show="headings", height=5,
                                      columns=("id", "name"))
        for col, width in (("id", 60), ("name", 220)):
            self.bin_table.heading(col, text=col)
            self.bin_table.column(col, width=width, stretch=True)
        self.bin_table.pack(fill="both", expand=True, pady=5)
        buttons = ttk.Frame(routing_tab)
        buttons.pack(fill="x")
        ttk.Button(buttons, text="Add bin", command=self.add_bin).pack(side="left", padx=2)
        ttk.Button(buttons, text="Rename", command=self.rename_bin).pack(side="left", padx=2)
        ttk.Button(buttons, text="Remove bin", command=self.remove_bin).pack(
            side="left", padx=2)
        ttk.Label(routing_tab, text=(
            "Unmapped classes and class 0 always route to Reject. "
            "This profile describes bins; motor control remains on the MCU."
        ), wraplength=330).pack(fill="x", pady=10)

        ttk.Label(lighting_tab, text="12 × WS2812B camera ring",
                  font=("TkDefaultFont", 11, "bold")).pack(anchor="w", pady=(0, 10))
        ttk.Checkbutton(lighting_tab, text="Enable on Raspberry Pi",
                        variable=self.light_enabled).pack(anchor="w", pady=(0, 12))
        ttk.Label(lighting_tab, text="Uniform RGB illumination (R,G,B; 0–255)").pack(
            anchor="w")
        rgb_row = ttk.Frame(lighting_tab)
        rgb_row.pack(fill="x", pady=(5, 8))
        ttk.Entry(rgb_row, textvariable=self.light_rgb, width=16).pack(
            side="left", fill="x", expand=True)
        ttk.Button(rgb_row, text="Choose color…", command=self.choose_light_color).pack(
            side="left", padx=(5, 0))
        self.light_preview = tk.Label(lighting_tab, text="", bg="#FFFFFF",
                                      height=3, relief="solid")
        self.light_preview.pack(fill="x", pady=(0, 12))
        self.light_rgb.trace_add("write", lambda *_: self.update_light_preview())
        self.update_light_preview()
        ttk.Label(lighting_tab, text="Light stabilization delay (ms)").pack(
            anchor="w")
        ttk.Entry(lighting_tab, textvariable=self.light_settle, width=12).pack(
            anchor="w", pady=(5, 12))
        ttk.Label(lighting_tab, text=(
            "All 12 pixels share one RGB value. Pi SPI0 MOSI / BCM10 "
            "(physical pin 19) through a 5 V level shifter.\n\n"
            "This tab saves the lighting color with crop, HSV classes "
            "and bin routes in one JSON profile. Desktop tests cannot "
            "power the Pi ring or relight captured frames."
        ), wraplength=340, justify="left").pack(anchor="w", pady=6)

        foot = ttk.Frame(self.window, padding=9)
        foot.pack(fill="x")
        ttk.Button(foot, text="Validate / Test current image", command=self.validate_test).pack(
            side="left")
        ttk.Button(foot, text="Apply to desktop", command=self.apply).pack(
            side="right", padx=3)
        ttk.Button(foot, text="Close", command=self.close).pack(side="right", padx=3)

        self.populate_tables()
        self.redraw()
        self.window.grab_set()

    def invalidate_test(self):
        self.test_result = None
        self.test_var.set("Settings changed — Validate / Test current image again.")

    def close(self):
        self.window.grab_release()
        self.window.destroy()

    def dimensions(self):
        return tuple(self.profile["region"]["reference_size"])

    def capture(self):
        frame = self.frame_getter()
        if frame is None:
            self.messagebox.showwarning("No current image", "Open an image, video or webcam first.",
                                        parent=self.window)
            return
        frame = frame.copy()
        new_size = [frame.shape[1], frame.shape[0]]
        if new_size != self.profile["region"]["reference_size"]:
            try:
                margin = int(self.margin_var.get())
            except ValueError:
                self.status_var.set("Crop margin must be an integer; cannot update reference.")
                return
            self.profile["region"] = {
                "shape": "rectangle", "bounds": [0, 0, *new_size],
                "margin_px": margin, "reference_size": new_size,
            }
            self.shape_var.set("rectangle")
            self.status_var.set("Frame resolution changed; crop reset to full frame for safety.")
        else:
            self.status_var.set("Captured fresh camera/reference frame")
        self.reference = frame
        self.invalidate_test()
        self.redraw()

    def collect(self):
        profile = deepcopy(self.profile)
        profile["name"] = self.name_var.get().strip()
        profile["region"]["shape"] = self.shape_var.get()
        profile["region"]["margin_px"] = int(self.margin_var.get())
        # Keep expected_center (not exposed by the dialog's threshold fields).
        # Replacing the mapping here dropped this required profile field.
        profile["thresholds"].update({
            k: (int(v.get()) if k in INTEGER_THRESHOLDS else float(v.get()))
            for k, v in self.threshold_vars.items()
        })
        profile["thresholds"]["expected_center"] = [
            float(v.get()) for v in self.center_vars
        ]
        if hasattr(self, "method_var"):
            backend = self.method_var.get()
            profile["method"] = (
                {"backend": backend, "model": self.model_var.get().strip(),
                 "confidence_threshold": float(self.confidence_var.get())}
                if backend in ("onnx", "classical") else {"backend": backend}
            )
        profile["lighting"] = {
            "enabled": bool(self.light_enabled.get()),
            "rgb": parse_rgb(self.light_rgb.get()),
            "pixel_count": 12,
            "settle_ms": int(self.light_settle.get()),
        }
        return validate_profile(profile)

    def method_changed(self):
        if self.method_var.get() in ("onnx", "classical"):
            self.onnx_frame.pack(fill="x", pady=(0, 6))
        else:
            self.onnx_frame.pack_forget()
        self.invalidate_test()

    def update_light_preview(self):
        try:
            r, g, b = parse_rgb(self.light_rgb.get())
        except ValueError:
            self.light_preview.configure(text="Invalid RGB", bg="#EEEEEE", fg="#B91C1C")
            return
        luminance = 0.2126 * r + 0.7152 * g + 0.0722 * b
        self.light_preview.configure(bg=f"#{r:02X}{g:02X}{b:02X}",
                                     fg="#000000" if luminance >= 140 else "#FFFFFF",
                                     text=f"#{r:02X}{g:02X}{b:02X}")

    def choose_light_color(self):
        from tkinter import colorchooser
        try:
            current = tuple(parse_rgb(self.light_rgb.get()))
        except ValueError:
            current = (255, 255, 255)
        selected, _ = colorchooser.askcolor(color=current, parent=self.window,
                                            title="Camera ring illumination")
        if selected is not None:
            self.light_rgb.set(",".join(str(round(value)) for value in selected))

    def fill_fields(self):
        self.name_var.set(self.profile["name"])
        method = self.profile.get("method", {"backend": "localized_hsv"})
        self.method_var.set(method["backend"])
        self.model_var.set(method.get("model", ""))
        self.confidence_var.set(str(method.get("confidence_threshold", 0.7)))
        self.shape_var.set(self.profile["region"]["shape"])
        self.margin_var.set(str(self.profile["region"].get("margin_px", 0)))
        for key in THRESHOLD_FIELDS:
            self.threshold_vars[key].set(str(self.profile["thresholds"][key]))
        for variable, center in zip(self.center_vars,
                                    self.profile["thresholds"]["expected_center"]):
            variable.set(str(center))
        light = self.profile["lighting"]
        self.light_enabled.set(light["enabled"])
        self.light_rgb.set(",".join(map(str, light["rgb"])))
        self.light_settle.set(str(light["settle_ms"]))
        self.populate_tables()
        self.redraw()

    def load_json(self):
        path = self.filedialog.askopenfilename(
            parent=self.window, filetypes=[("JSON color profile", "*.json")])
        if not path:
            return
        try:
            new_profile = load_profile(path)
            new_profile.setdefault("lighting", deepcopy(self.base_config["lighting"]))
            config_from_profile(new_profile, self.base_config)
            self.profile = new_profile
            self.fill_fields()
            self.invalidate_test()
            self.status_var.set(f"Loaded {path}")
        except Exception as exc:
            self.messagebox.showerror("Invalid JSON profile", str(exc), parent=self.window)

    def save_json(self):
        try:
            profile = self.collect()
        except (ValueError, TypeError) as exc:
            self.messagebox.showerror("Invalid profile", str(exc), parent=self.window)
            return
        path = self.filedialog.asksaveasfilename(
            parent=self.window, defaultextension=".json", initialfile="color-sort.json",
            filetypes=[("JSON color profile", "*.json")])
        if path:
            try:
                save_profile(path, profile)
                self.profile = profile
                if self.on_save is not None:
                    self.on_save(profile, path)
                self.status_var.set(f"Saved {path}")
            except OSError as exc:
                self.messagebox.showerror("Unable to save profile", str(exc), parent=self.window)

    def apply(self):
        try:
            profile = self.collect()
            config = config_from_profile(profile, self.base_config)
            DesktopProcessor(config)
            self.on_apply(profile, config)
            self.profile = profile
            self.status_var.set("Profile applied to running desktop classifier")
        except (ValueError, TypeError, OSError, ImportError) as exc:
            self.messagebox.showerror("Cannot apply profile", str(exc), parent=self.window)

    def full_frame(self):
        width, height = self.dimensions()
        self.shape_var.set("rectangle")
        self.profile["region"]["bounds"] = [0, 0, width, height]
        self.invalidate_test()
        self.redraw()

    def new_polygon(self):
        # Clear the inherited rectangle corners before freehand annotation.
        self.shape_var.set("polygon")
        self.profile["region"]["points"] = []
        self.invalidate_test()
        self.status_var.set("Add polygon vertices by clicking the camera frame.")
        self.redraw()

    def shape_changed(self):
        if not hasattr(self, "canvas"):
            return
        region = self.profile["region"]
        shape = self.shape_var.get()
        if shape == "polygon" and len(region.get("points", [])) < 3:
            x, y, w, h = region.get("bounds", [0, 0, *self.dimensions()])
            region["points"] = [[x, y], [x + w - 1, y],
                                [x + w - 1, y + h - 1], [x, y + h - 1]]
        elif shape in ("rectangle", "ellipse") and "bounds" not in region:
            points = region.get("points", [])
            if len(points) >= 3:
                xs, ys = zip(*points)
                region["bounds"] = [min(xs), min(ys), max(xs) - min(xs) + 1,
                                    max(ys) - min(ys) + 1]
            else:
                region["bounds"] = [0, 0, *self.dimensions()]
        region["shape"] = shape
        self.invalidate_test()
        self.redraw()

    def image_point(self, event):
        if self.canvas_geometry is None:
            return None
        ox, oy, scale, width, height = self.canvas_geometry
        if not (ox <= event.x <= ox + width * scale and
                oy <= event.y <= oy + height * scale):
            return None
        x = int(round((event.x - ox) / scale))
        y = int(round((event.y - oy) / scale))
        return [max(0, min(width - 1, x)), max(0, min(height - 1, y))]

    def press(self, event):
        point = self.image_point(event)
        if point is None:
            return
        if self.sample_mode:
            self.sample_mode = False
            self.sample_hue(point)
            return
        if self.center_mode:
            self.center_mode = False
            self.sample_center(point)
            return
        if self.shape_var.get() == "polygon":
            points = self.profile["region"].setdefault("points", [])
            if len(points) >= 128:
                self.status_var.set("Maximum 128 polygon vertices")
                return
            if not points or point != points[-1]:
                points.append(point)
            self.invalidate_test()
            self.redraw()
        else:
            self.start_point = point
            self.preview_end = point

    def move(self, event):
        if self.start_point is None:
            return
        point = self.image_point(event)
        if point is not None:
            self.preview_end = point
            self.redraw()

    def release(self, event):
        if self.start_point is None:
            return
        end = self.image_point(event) or self.preview_end
        x0, y0 = self.start_point
        x1, y1 = end
        self.start_point = self.preview_end = None
        if abs(x1 - x0) < 2 or abs(y1 - y0) < 2:
            self.status_var.set("Drag a region at least 3x3 pixels.")
            self.redraw()
            return
        self.profile["region"]["bounds"] = [
            min(x0, x1), min(y0, y1), abs(x1 - x0) + 1, abs(y1 - y0) + 1]
        self.invalidate_test()
        self.redraw()

    def finish_polygon(self, event=None):
        if self.shape_var.get() == "polygon":
            pts = self.profile["region"].get("points", [])
            if len(pts) >= 3:
                # A Tk double click fires two single-clicks; remove duplicate point.
                if len(pts) >= 2 and pts[-1] == pts[-2]:
                    pts.pop()
                self.status_var.set("Polygon completed. Validate/Test to inspect crop.")
            else:
                self.status_var.set("Polygon requires at least three vertices.")
            self.redraw()

    def undo_polygon(self, event=None):
        if self.shape_var.get() == "polygon":
            pts = self.profile["region"].get("points", [])
            if pts:
                pts.pop()
            self.invalidate_test()
            self.redraw()

    def populate_tables(self):
        self.invalidate_test()
        self.bin_table.delete(*self.bin_table.get_children())
        for b in self.profile["bins"]:
            self.bin_table.insert("", "end", iid=str(b["id"]), values=(b["id"], b["name"]))
        self.color_table.delete(*self.color_table.get_children())
        for c in self.profile["colors"]:
            target = destination(self.profile, c["id"])
            self.color_table.insert("", "end", iid=str(c["id"]), values=(
                c["id"], c["label"], c.get("hue", "—"), c.get("hue_tolerance", "default"),
                f"{target['id']}: {target['name']}"))
        self.destination_box["values"] = [
            f"{b['id']}: {b['name']}" for b in self.profile["bins"]]
        self.route_var.set("")

    def select_color(self):
        ids = self.color_table.selection()
        if ids:
            b = destination(self.profile, int(ids[0]))
            self.route_var.set(f"{b['id']}: {b['name']}")

    def assign_route(self):
        ids = self.color_table.selection()
        if not ids or not self.route_var.get():
            return
        bid = int(self.route_var.get().split(":", 1)[0])
        self.profile["routes"][ids[0]] = bid
        self.populate_tables()
        self.color_table.selection_set(ids[0])

    def add_color(self):
        ids = [c["id"] for c in self.profile["colors"]]
        cid = next(i for i in range(1, 65536) if i not in ids)
        cls = {"id": cid, "label": f"Class {cid}"}
        if self.method_var.get() == "localized_hsv":
            cls["hue"] = 0
        self.profile["colors"].append(cls)
        self.profile["routes"][str(cid)] = self.profile["reject_bin"]
        self.populate_tables()
        self.color_table.selection_set(str(cid))
        self.edit_color()

    def edit_color(self):
        selected = self.color_table.selection()
        if not selected:
            return
        color = next(c for c in self.profile["colors"] if c["id"] == int(selected[0]))
        code = self.simpledialog.askinteger(
            "Output code", "UART output code / class ID (positive integer):",
            initialvalue=color["id"], minvalue=1, maxvalue=65535, parent=self.window)
        if code is None:
            return
        if code != color["id"] and any(c["id"] == code for c in self.profile["colors"]):
            self.messagebox.showerror("Duplicate output code",
                                      f"Output code {code} is already used.", parent=self.window)
            return
        label = self.simpledialog.askstring("Color", "Label:", initialvalue=color["label"],
                                            parent=self.window)
        if label is None:
            return
        updates = {"id": code, "label": label.strip()}
        if self.method_var.get() == "localized_hsv":
            hue = self.simpledialog.askfloat(
                "HSV hue", "Hue (0–179.999):",
                initialvalue=color.get("hue", 0), minvalue=0,
                maxvalue=179.999, parent=self.window)
            if hue is None:
                return
            tolerance = self.simpledialog.askfloat(
                "HSV tolerance", "Maximum circular hue distance (0–90):",
                initialvalue=color.get(
                    "hue_tolerance", float(self.threshold_vars["max_hue_distance"].get())),
                minvalue=0.001, maxvalue=90, parent=self.window)
            if tolerance is None:
                return
            updates.update(hue=hue, hue_tolerance=tolerance)
        old_id = color["id"]
        color.update(updates)
        if code != old_id:
            self.profile["routes"][str(code)] = self.profile["routes"].pop(
                str(old_id), self.profile["reject_bin"])
        self.populate_tables()
        self.color_table.selection_set(str(code))

    def remove_color(self):
        selected = self.color_table.selection()
        if not selected or len(self.profile["colors"]) <= 1:
            return
        cid = int(selected[0])
        self.profile["colors"] = [c for c in self.profile["colors"] if c["id"] != cid]
        self.profile["routes"].pop(str(cid), None)
        self.populate_tables()

    def pick_center(self):
        if self.reference is None:
            self.status_var.set("Capture an image before selecting expected center.")
        else:
            self.center_mode = True
            self.sample_mode = False
            self.status_var.set("Click the expected object placement inside the cropped image.")

    def sample_center(self, point):
        try:
            region = deepcopy(self.profile["region"])
            region["shape"] = self.shape_var.get()
            region["margin_px"] = int(self.margin_var.get())
            width, height = self.dimensions()
            bounds, mask = region_mask(region, width, height)
        except (ValueError, TypeError) as exc:
            self.status_var.set(f"Cannot place center: {exc}")
            return
        x, y, w, h = bounds
        px, py = point
        if not (x <= px < x + w and y <= py < y + h and mask[py-y, px-x]):
            self.status_var.set("Pick a point inside the effective (cyan) crop mask.")
            return
        self.center_vars[0].set(str(round((px - x) / w, 4)))
        self.center_vars[1].set(str(round((py - y) / h, 4)))
        self.status_var.set(f"Expected object center set to pixel ({px}, {py})")
        self.redraw()

    def pick_hue(self):
        if not self.color_table.selection():
            self.status_var.set("Select a color class to set its hue.")
        elif self.reference is None:
            self.status_var.set("Capture a current image before sampling hue.")
        else:
            self.sample_mode = True
            self.status_var.set("Click a representative object pixel on the image.")

    def sample_hue(self, point):
        if self.reference is None:
            return
        x, y = point
        patch = self.reference[max(0, y-2):y+3, max(0, x-2):x+3]
        hsv = cv2.cvtColor(patch, cv2.COLOR_RGB2HSV)
        # Circularly average red near the 0/179 wraparound, not linear median.
        hue = hsv[:, :, 0].astype(float)
        saturated = hsv[:, :, 1] >= 40
        if not np.any(saturated):
            self.status_var.set("Selected pixels are too desaturated to determine hue.")
            return
        angle = hue[saturated] * (2 * np.pi / 180)
        mean = (np.arctan2(np.sin(angle).mean(), np.cos(angle).mean())
                * 180 / (2 * np.pi)) % 180
        cid = int(self.color_table.selection()[0])
        next(c for c in self.profile["colors"] if c["id"] == cid)["hue"] = round(float(mean), 2)
        self.populate_tables()
        self.color_table.selection_set(str(cid))
        self.status_var.set(f"Sampled class {cid}: hue {mean:.2f}")

    def add_bin(self):
        ids = [b["id"] for b in self.profile["bins"]]
        bid = next(i for i in range(1, 65536) if i not in ids)
        name = self.simpledialog.askstring(
            "Add bin", "Bin name:", initialvalue=f"Bin {bid}", parent=self.window)
        if name and name.strip():
            self.profile["bins"].append({"id": bid, "name": name.strip()})
            self.populate_tables()

    def rename_bin(self):
        selected = self.bin_table.selection()
        if not selected:
            return
        bin_row = next(b for b in self.profile["bins"] if b["id"] == int(selected[0]))
        name = self.simpledialog.askstring(
            "Rename bin", "Bin name:", initialvalue=bin_row["name"], parent=self.window)
        if name and name.strip():
            bin_row["name"] = name.strip()
            self.populate_tables()

    def remove_bin(self):
        selected = self.bin_table.selection()
        if not selected:
            return
        bid = int(selected[0])
        if bid == self.profile["reject_bin"]:
            self.messagebox.showinfo(
                "Reserved bin", "The reject destination cannot be removed.",
                parent=self.window)
            return
        if len(self.profile["bins"]) <= 2:
            self.status_var.set("Keep at least one physical bin and the reject destination.")
            return
        self.profile["bins"] = [b for b in self.profile["bins"] if b["id"] != bid]
        for key, value in self.profile["routes"].items():
            if value == bid:
                self.profile["routes"][key] = self.profile["reject_bin"]
        self.populate_tables()

    def validate_test(self):
        """Run actual production inference on the most recent available frame."""
        frame = self.frame_getter()
        if frame is None:
            self.test_var.set("NO IMAGE — open a camera/video/image before testing.")
            self.status_var.set("Test did not run; no current RGB frame exists.")
            return
        frame = frame.copy()
        try:
            profile = self.collect()
            result, bin_row = classify_current_frame(profile, frame, self.base_config)
        except (ValueError, TypeError, OSError, ImportError) as exc:
            self.test_var.set(f"TEST FAILED: {exc}")
            self.status_var.set("No routing decision produced.")
            return
        self.reference = frame
        self.profile = profile
        self.test_result = result
        reason = result.details.get("reason")
        self.test_var.set(
            f"{result.label} (class {result.class_id}) → {bin_row['name']} "
            f"(bin {bin_row['id']}) | score {result.score:.3f} | "
            f"{result.latency_ms:.1f} ms" + (f" | reject: {reason}" if reason else ""))
        self.status_var.set(
            "Test used the current captured frame; desktop cannot physically "
            "apply the configured LED color."
        )
        self.redraw()

    def redraw(self):
        if not hasattr(self, "canvas"):
            return
        canvas = self.canvas
        canvas.delete("all")
        if self.reference is None:
            canvas.create_text(canvas.winfo_width() // 2, canvas.winfo_height() // 2,
                               text="No camera frame available. Capture current frame.",
                               fill="white")
            return
        height, width = self.reference.shape[:2]
        cw, ch = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        scale = min(cw / width, ch / height)
        dw, dh = max(1, round(width * scale)), max(1, round(height * scale))
        ox, oy = (cw - dw) // 2, (ch - dh) // 2
        self.photo = self.ImageTk.PhotoImage(
            self.Image.fromarray(self.reference).resize(
                (dw, dh), self.Image.Resampling.BILINEAR))
        canvas.create_image(ox, oy, image=self.photo, anchor="nw")
        self.canvas_geometry = (ox, oy, scale, width, height)

        def scaled(point):
            return (ox + point[0] * scale, oy + point[1] * scale)

        region = self.profile["region"]
        shape = self.shape_var.get()
        if shape in ("rectangle", "ellipse"):
            x, y, w, h = region.get("bounds", [0, 0, width, height])
            if self.start_point and self.preview_end:
                x0, y0 = self.start_point
                x1, y1 = self.preview_end
                x, y, w, h = min(x0, x1), min(y0, y1), abs(x1-x0)+1, abs(y1-y0)+1
            x0, y0 = scaled((x, y))
            x1, y1 = scaled((x+w-1, y+h-1))
            draw = canvas.create_rectangle if shape == "rectangle" else canvas.create_oval
            draw(x0, y0, x1, y1, outline="#facc15", width=3)
        else:
            pts = region.get("points", [])
            if pts:
                coords = [num for p in pts for num in scaled(p)]
                if len(pts) >= 3:
                    canvas.create_polygon(*coords, fill="", outline="#facc15", width=3)
                elif len(pts) >= 2:
                    canvas.create_line(*coords, fill="#facc15", width=3)
                for point in pts:
                    px, py = scaled(point)
                    canvas.create_oval(px-4, py-4, px+4, py+4,
                                       fill="#facc15", outline="#17202b")

        # Draw effective expanded mask boundary, so the crop margin is visible.
        try:
            overlay_region = deepcopy(region)
            overlay_region["shape"] = shape
            overlay_region["margin_px"] = int(self.margin_var.get())
            bounds, mask = region_mask(overlay_region, width, height)
            mx, my = bounds[:2]
            try:
                fx, fy = (float(v.get()) for v in self.center_vars)
                if 0 <= fx <= 1 and 0 <= fy <= 1:
                    px, py = scaled((mx + bounds[2]*fx, my + bounds[3]*fy))
                    canvas.create_line(px-12, py, px+12, py, fill="#ff6b6b", width=2)
                    canvas.create_line(px, py-12, px, py+12, fill="#ff6b6b", width=2)
            except ValueError:
                pass
            contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL,
                                           cv2.CHAIN_APPROX_SIMPLE)
            for contour in contours:
                if len(contour) < 2:
                    continue
                points = contour[:, 0, :]
                # Simplify high-resolution curves to bound UI work.
                points = cv2.approxPolyDP(points, 1.2, True)[:, 0, :]
                coords = [n for px, py in points for n in scaled((int(px)+mx, int(py)+my))]
                if len(coords) >= 4:
                    canvas.create_line(*coords, *coords[:2], fill="#22d3ee",
                                       width=1, dash=(5, 3))
        except (ValueError, TypeError):
            pass

        if self.test_result and "bbox" in self.test_result.details:
            x, y, w, h = self.test_result.details["bbox"]
            canvas.create_rectangle(*scaled((x, y)), *scaled((x+w, y+h)),
                                    outline="#34d399", width=3)

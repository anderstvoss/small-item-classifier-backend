"""Production profile workspace for the desktop test bench.

A staged profile is distinct from the running diagnostic configuration.
Importing, editing or changing lighting never silently changes the Pi/UART
runtime or energizes SPI. The operator explicitly applies a valid profile.
"""
from copy import deepcopy
from pathlib import Path

from .color_profile import (
    classify_current_frame, config_from_profile, default_profile, destination,
    load_profile, save_profile, validate_profile,
)
from .desktop_core import DesktopProcessor
from .color_profile_dialog import ColorProfileDialog, parse_rgb


class ProfileWorkspace:
    """Two persistent Tk tabs: production profile and profile-bound lighting."""

    def __init__(self, app, profile_tab, lighting_tab, physical_lighting=False):
        from tkinter import ttk

        self.app = app
        self.ttk = ttk
        self.draft = None
        self.path = None
        tk = app.tk
        self.title = tk.StringVar(value="No production profile selected")
        self.path_text = tk.StringVar(value="Not saved")
        self.method_text = tk.StringVar(value="Method: —")
        self.test_text = tk.StringVar(value="Test a captured frame before deployment.")
        self.lighting_enabled = tk.BooleanVar(value=False)
        self.lighting_rgb = tk.StringVar(value="255,255,255")
        self.lighting_settle = tk.StringVar(value="250")

        ttk.Label(profile_tab, text="Production profiles",
                  font=("TkDefaultFont", 12, "bold")).pack(anchor="w")
        ttk.Label(profile_tab, text=(
            "Build a complete sorting recipe. Changes are staged until "
            "Apply; diagnostic tools remain available in the other tabs."
        ), wraplength=305).pack(anchor="w", pady=(5, 12))
        ttk.Label(profile_tab, textvariable=self.title,
                  font=("TkDefaultFont", 10, "bold"),
                  wraplength=305).pack(anchor="w", pady=(0, 3))
        ttk.Label(profile_tab, textvariable=self.method_text,
                  wraplength=305).pack(anchor="w", pady=2)
        ttk.Label(profile_tab, textvariable=self.path_text,
                  wraplength=305).pack(anchor="w", pady=(2, 10))

        buttons = ttk.Frame(profile_tab)
        buttons.pack(fill="x", pady=3)
        ttk.Button(buttons, text="New", command=self.new).pack(
            side="left", fill="x", expand=True, padx=2)
        ttk.Button(buttons, text="Duplicate", command=self.duplicate).pack(
            side="left", fill="x", expand=True, padx=2)
        ttk.Button(buttons, text="Import JSON…", command=self.import_json).pack(
            side="left", fill="x", expand=True, padx=2)
        ttk.Button(profile_tab, text="Edit classes, crop & methods…",
                   command=self.edit).pack(fill="x", pady=(8, 4))

        ttk.Label(profile_tab, text="Output mapping (0 = reject)").pack(
            anchor="w", pady=(12, 4))
        self.table = ttk.Treeview(
            profile_tab, columns=("code", "name", "destination"),
            show="headings", height=9)
        for col, label, width in (
            ("code", "Code", 45), ("name", "Class", 92),
            ("destination", "Bin", 130)
        ):
            self.table.heading(col, text=label)
            self.table.column(col, width=width, stretch=True)
        self.table.pack(fill="both", expand=True, pady=(0, 5))
        ttk.Label(profile_tab, text=(
            "Codes 1–9 for byte UART; 0 is always UNKNOWN/reject. "
            "Bin destinations are logical, not MCU GPIO pins."
        ), wraplength=305).pack(anchor="w", pady=(3, 8))
        ttk.Button(profile_tab, text="Validate / Test current frame",
                   command=self.test).pack(fill="x", pady=3)
        ttk.Label(profile_tab, textvariable=self.test_text,
                  wraplength=305).pack(anchor="w", pady=5)
        ttk.Button(profile_tab, text="Apply staged profile to desktop",
                   command=self.apply).pack(fill="x", pady=(9, 3))
        ttk.Button(profile_tab, text="Export JSON…",
                   command=self.export_json).pack(fill="x", pady=3)

        ttk.Label(lighting_tab, text="Lighting · selected production profile",
                  font=("TkDefaultFont", 11, "bold"),
                  wraplength=300).pack(anchor="w", pady=(0, 8))
        ttk.Label(lighting_tab, text=(
            "Each set of classification classes has its own illumination. "
            "These values are exported in the same JSON profile."
        ), wraplength=305).pack(anchor="w", pady=(0, 12))
        ttk.Checkbutton(lighting_tab, text="Enable 12-pixel Pi ring",
                        variable=self.lighting_enabled).pack(anchor="w", pady=4)
        ttk.Label(lighting_tab, text="RGB (0–255), common to all 12 pixels").pack(
            anchor="w", pady=(9, 3))
        rgb_row = ttk.Frame(lighting_tab)
        rgb_row.pack(fill="x")
        ttk.Entry(rgb_row, textvariable=self.lighting_rgb).pack(
            side="left", fill="x", expand=True)
        ttk.Button(rgb_row, text="Pick…", command=self.pick_color).pack(
            side="left", padx=(6, 0))
        self.swatch = tk.Label(lighting_tab, text="#FFFFFF", bg="#FFFFFF",
                               height=3, relief="solid")
        self.swatch.pack(fill="x", pady=(9, 12))
        self.lighting_rgb.trace_add("write", lambda *_: self.preview_light())
        ttk.Label(lighting_tab, text="LED settling delay before camera open (ms)").pack(
            anchor="w", pady=(0, 3))
        ttk.Entry(lighting_tab, textvariable=self.lighting_settle).pack(
            fill="x", pady=(0, 12))
        ttk.Button(lighting_tab, text="Stage lighting for this profile",
                   command=self.stage_light).pack(fill="x", pady=4)
        ttk.Label(lighting_tab, text=(
            "Stage lighting, then Apply on Profiles. Color is not changed "
            "on already-captured images. Recalibrate thresholds after changing LEDs."
        ), wraplength=305).pack(anchor="w", pady=(10, 14))
        if physical_lighting:
            ttk.Separator(lighting_tab).pack(fill="x", pady=10)
            ttk.Label(lighting_tab, text=(
                "Manual physical SPI preview (stop appliance service first). "
                "Uses the APPLIED profile, not staged values."
            ), wraplength=305).pack(anchor="w", pady=(0, 8))
            ttk.Button(lighting_tab, text="Apply profile RGB to real LEDs",
                       command=app.apply_physical_rgb).pack(fill="x", pady=3)
            ttk.Button(lighting_tab, text="LEDs off / release SPI",
                       command=app.release_physical_rgb).pack(fill="x", pady=3)
        else:
            ttk.Label(lighting_tab, text=(
                "This is a software-only editor. For manual hardware preview, "
                "restart the GUI with --physical-lighting after stopping the Pi service."
            ), wraplength=305).pack(anchor="w", pady=9)
        self.preview_light()

    def _frame_size(self):
        frame = self.app.current_frame()
        if frame is not None:
            return frame.shape[1], frame.shape[0]
        camera = self.app.config["camera"]
        return camera["width"], camera["height"]

    def set_draft(self, profile, path=None):
        """Validate before replacing the staged copy; do not reconfigure runtime."""
        self.draft = validate_profile(profile)
        self.path = Path(path) if path else None
        p = self.draft
        self.title.set(p["name"] + " · staged")
        self.path_text.set(str(self.path) if self.path else "Not saved")
        method = p.get("method", {"backend": "localized_hsv"})
        self.method_text.set("Method: " + method["backend"])
        self.table.delete(*self.table.get_children())
        for cls in p["colors"]:
            route = destination(p, cls["id"])
            self.table.insert("", "end",
                              values=(cls["id"], cls["label"],
                                      f"{route['id']}: {route['name']}"))
        light = p.get("lighting", self.app.config["lighting"])
        self.lighting_enabled.set(light["enabled"])
        self.lighting_rgb.set(",".join(map(str, light["rgb"])))
        self.lighting_settle.set(str(light["settle_ms"]))
        self.test_text.set("Profile staged; test a real image before deployment.")

    def set_active(self, profile, path=None):
        self.set_draft(profile, path=path)
        self.title.set(self.draft["name"] + " · active on desktop")

    def new(self):
        try:
            self.set_draft(default_profile(self.app.config, self._frame_size()))
        except (ValueError, TypeError) as exc:
            self.app.messagebox.showerror("Cannot create profile", str(exc))

    def duplicate(self):
        if self.draft is None:
            self.new()
            return
        name = self.app.simpledialog.askstring(
            "Duplicate profile", "New profile name:",
            initialvalue=self.draft["name"] + " copy", parent=self.app.root)
        if name is None:
            return
        profile = deepcopy(self.draft)
        profile["name"] = name.strip()
        try:
            self.set_draft(profile)
        except ValueError as exc:
            self.app.messagebox.showerror("Invalid profile name", str(exc))

    def import_json(self):
        path = self.app.filedialog.askopenfilename(
            parent=self.app.root, filetypes=[("Classifier JSON profile", "*.json")])
        if not path:
            return
        try:
            self.set_draft(load_profile(path), path=path)
            self.app.status.set(f"Profile imported (staged): {Path(path).name}")
        except (ValueError, TypeError, OSError) as exc:
            self.app.messagebox.showerror("Import failed", str(exc))

    def export_json(self):
        if self.draft is None:
            self.app.messagebox.showerror("No profile", "Create or import a profile first.")
            return
        path = self.app.filedialog.asksaveasfilename(
            parent=self.app.root, defaultextension=".json",
            initialfile=(self.path.name if self.path else "sort-profile.json"),
            filetypes=[("Classifier JSON profile", "*.json")])
        if not path:
            return
        try:
            save_profile(path, self.draft)
            self.path = Path(path)
            self.path_text.set(str(self.path))
            self.app.status.set(f"Exported profile: {self.path.name}")
        except (ValueError, TypeError, OSError) as exc:
            self.app.messagebox.showerror("Export failed", str(exc))

    def edit(self):
        if self.draft is None:
            self.new()
        if self.draft is None:
            return
        try:
            ColorProfileDialog(self.app.root, self.app.current_frame,
                               self.app.config, self.draft, self._on_editor_apply,
                               on_save=self.set_draft)
        except (ValueError, TypeError, OSError) as exc:
            self.app.messagebox.showerror("Profile editor", str(exc))

    def _on_editor_apply(self, profile, config):
        self.app.accept_color_profile(profile, config)

    def _validated_config(self):
        if self.draft is None:
            raise ValueError("create or import a profile first")
        profile = validate_profile(self.draft)
        config = config_from_profile(profile, self.app.config)
        DesktopProcessor(config)  # reject unavailable ONNX model before activating
        return profile, config

    def apply(self):
        try:
            profile, config = self._validated_config()
            self.app.accept_color_profile(profile, config)
        except (ValueError, TypeError, OSError, ImportError) as exc:
            self.app.messagebox.showerror("Cannot apply production profile", str(exc))

    def test(self):
        try:
            if self.draft is None:
                raise ValueError("create or import a profile first")
            result, bin_row = classify_current_frame(
                self.draft, self.app.current_frame(), self.app.config)
            self.test_text.set(
                f"Code {result.class_id} ({result.label}) → {bin_row['name']} "
                f"| score {result.score:.3f} | {result.latency_ms:.1f} ms")
        except (ValueError, TypeError, OSError, ImportError) as exc:
            self.test_text.set(f"Test unavailable: {exc}")

    def stage_light(self):
        if self.draft is None:
            self.app.messagebox.showerror("No profile", "Create or import a profile first.")
            return
        try:
            p = deepcopy(self.draft)
            p["lighting"] = {
                "enabled": bool(self.lighting_enabled.get()),
                "rgb": parse_rgb(self.lighting_rgb.get()),
                "pixel_count": 12,
                "settle_ms": int(self.lighting_settle.get()),
            }
            self.set_draft(p, self.path)
            self.app.status.set("Lighting staged with profile; Apply to activate")
        except (ValueError, TypeError) as exc:
            self.app.messagebox.showerror("Invalid lighting", str(exc))

    def pick_color(self):
        from tkinter import colorchooser
        try:
            rgb = parse_rgb(self.lighting_rgb.get())
        except ValueError:
            rgb = [255, 255, 255]
        selected, _ = colorchooser.askcolor(
            color=tuple(rgb), parent=self.app.root, title="Profile lighting RGB")
        if selected is not None:
            self.lighting_rgb.set(",".join(str(round(x)) for x in selected))

    def preview_light(self):
        try:
            r, g, b = parse_rgb(self.lighting_rgb.get())
            brightness = 0.2126 * r + 0.7152 * g + 0.0722 * b
            self.swatch.configure(bg=f"#{r:02x}{g:02x}{b:02x}",
                                  fg="black" if brightness >= 140 else "white",
                                  text=f"#{r:02X}{g:02X}{b:02X}")
        except ValueError:
            self.swatch.configure(bg="#eeeeee", fg="#b91c1c", text="Invalid RGB")

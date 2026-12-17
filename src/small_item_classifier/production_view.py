"""Read-only production monitor. Never sends control or UART commands."""
from datetime import datetime
import math
from pathlib import Path
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageDraw, ImageTk

from .desktop_core import SnapshotSource


def event_time(row):
    return datetime.fromtimestamp(row["timestamp"]).strftime("%H:%M:%S.%f")[:-3]


def timing(value):
    return "—" if value is None else f"{value:.1f} ms"


def gallery_image(image, row, view, size=(280, 180)):
    """Render historical geometry on a copy of the downsampled source image."""
    image = image.convert("RGB")
    frame_size = row.get("decision_frame_size")
    crop = row.get("decision_crop")
    obj = row.get("decision_object")
    if not frame_size or min(frame_size) <= 0:
        image.thumbnail(size)
        return image
    fw, fh = frame_size
    iw, ih = image.size
    # History stores a bounded thumbnail, not necessarily the original size.
    def bounds(box):
        if not box:
            return None
        x, y, w, h = box
        left = max(0, min(iw, int(x * iw / fw)))
        top = max(0, min(ih, int(y * ih / fh)))
        right = max(0, min(iw, math.ceil((x + w) * iw / fw)))
        bottom = max(0, min(ih, math.ceil((y + h) * ih / fh)))
        return (left, top, right, bottom) if right > left and bottom > top else None

    region = bounds(crop)
    detected = bounds(obj)
    viewport = region if view == "Cropped" and region else (0, 0, iw, ih)
    image = image.crop(viewport)
    vw, vh = image.size
    image.thumbnail(size)
    dw, dh = image.size
    draw = ImageDraw.Draw(image)

    def overlay(box, color):
        if box is None:
            return
        x0, y0, x1, y1 = viewport
        left, top = max(box[0], x0), max(box[1], y0)
        right, bottom = min(box[2], x1), min(box[3], y1)
        if right <= left or bottom <= top:
            return
        draw.rectangle((int((left-x0)*dw/vw), int((top-y0)*dh/vh),
                        min(dw-1, math.ceil((right-x0)*dw/vw)-1),
                        min(dh-1, math.ceil((bottom-y0)*dh/vh)-1)),
                       outline=color, width=2)

    if view == "Full frame":
        overlay(region, "#4be1f0")
    overlay(detected, "#70e572")
    return image


def matched_preview(state, revision):
    """Never draw a prediction over a different camera revision."""
    row = state.get("classification_preview") or {}
    return row if revision is not None and row.get("preview_revision") == revision else {}


def wire_caption(row):
    if not row:
        return "No sort response sent"
    return f"{event_time(row)} | {row.get('output')!r} | {row.get('label', '')}"


def decision_caption(row):
    kind = row.get("decision_kind")
    if kind == "injected":
        return "Injected output · no classifier decision"
    if kind == "model":
        return f"Model decision: {row['class_id']} · {row['label']} ({row['decision_backend']})"
    if kind != "hue":
        return "Decision metadata unavailable"
    parts = []
    hue = row.get("decision_mean_hue")
    center = row.get("decision_hue_center")
    tolerance = row.get("decision_hue_tolerance")
    if hue is not None:
        parts.append(f"Mean hue: {hue:.1f} (OpenCV 0–179)")
    if center is not None and tolerance is not None:
        parts.append(f"Rule: {center:.1f} ± {tolerance:.1f} (circular)")
    reason = row.get("decision_reason")
    if reason:
        parts.append("Reject: " + reason.replace("_", " "))
    elif not row.get("class_id"):
        parts.append("No accepted hue class")
    if not parts:
        parts.append("Hue measurement unavailable")
    return "\n".join(parts)


def geometry_caption(row, view="Full frame"):
    if "decision_crop" not in row:
        return "Historical crop unavailable"
    if row.get("decision_kind") == "injected":
        return "No inference crop"
    if row.get("decision_crop") is None:
        return ("Full-frame decision · green: detected component"
                if row.get("decision_object") else "Full-frame decision")
    shape = row.get("decision_region_shape", "rectangle")
    label = "Cyan: decision crop" if shape == "rectangle" else f"Cyan: decision bounds ({shape} mask)"
    if view == "Cropped":
        label = "Decision crop" if shape == "rectangle" else f"Decision bounds ({shape} mask)"
    if row.get("decision_object"):
        label += " · green: detected component"
    return label


class ProductionView(ttk.Frame):
    def __init__(self, parent, history_dir, on_exit):
        super().__init__(parent, padding=10)
        self.history_dir = Path(history_dir)
        self.profile = tk.StringVar(value="Waiting for applied profile")
        self.summary = tk.StringVar()
        self.layout = tk.StringVar(value="Live")
        self.count = tk.StringVar(value="12")
        self.gallery_view = tk.StringVar(value="Full frame")
        self.state = {}
        self.frame = None
        self.frame_key = None
        self.render_key = None
        self.rows_key = None
        self.photos = {}
        self.live_photo = None
        self.classified_photo = None
        self.classified_stream = SnapshotSource(str(self.history_dir.parent / "classification-preview.jpg"))
        self.classified_frame = None
        self.classified_result = {}
        self.classified_key = None
        header = ttk.Frame(self)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="PRODUCTION", font=("TkDefaultFont", 15, "bold")).pack(side="left")
        ttk.Label(header, textvariable=self.profile, width=40, anchor="w", font=("TkDefaultFont", 12, "bold")).pack(side="left", padx=12)
        ttk.Button(header, text="Exit production", command=on_exit).pack(side="right")
        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=(0, 8))
        for title in ("Live", "Gallery", "Classification stream"):
            ttk.Radiobutton(controls, text=title, value=title, variable=self.layout,
                            command=self._switch).pack(side="left", padx=4)
        ttk.Label(controls, text="Recent sorts:").pack(side="left", padx=(14, 4))
        select = ttk.Combobox(controls, width=4, state="readonly",
                              values=("6", "12", "18", "24"), textvariable=self.count)
        select.pack(side="left")
        select.bind("<<ComboboxSelected>>", lambda _: self._refresh_rows())
        self.gallery_controls = ttk.Frame(controls)
        ttk.Label(self.gallery_controls, text="Image:").pack(side="left", padx=(8, 2))
        for title in ("Full frame", "Cropped"):
            ttk.Radiobutton(self.gallery_controls, text=title, value=title,
                            variable=self.gallery_view,
                            command=self._refresh_rows).pack(side="left", padx=2)
        ttk.Label(controls, textvariable=self.summary, width=36, anchor="e").pack(side="right")
        self.live = ttk.Panedwindow(self, orient="horizontal")
        camera_panel = ttk.Frame(self.live)
        self.live.add(camera_panel, weight=3)
        self.canvas = tk.Canvas(camera_panel, bg="#111820", highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", lambda _: self._render_camera())
        self.crop_label = tk.StringVar()
        ttk.Label(camera_panel, textvariable=self.crop_label).pack(anchor="w")
        side = ttk.Frame(self.live)
        self.live.add(side, weight=2)
        ttk.Label(side, text="RECENT CLASSIFICATION RESPONSES", font=("TkDefaultFont", 10, "bold")).pack(anchor="w")
        table_frame = ttk.Frame(side)
        table_frame.pack(fill="both", expand=True)
        self.table = ttk.Treeview(table_frame, show="headings",
                                  columns=("time", "class", "inference", "response", "source"))
        for col, title, width in (("time", "Time", 100), ("class", "Class", 100),
                                  ("inference", "Inference", 78), ("response", "Response", 78),
                                  ("source", "Source", 70)):
            self.table.heading(col, text=title)
            self.table.column(col, width=width, minwidth=55)
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        self.table.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
        self.table.pack(fill="both", expand=True)
        self.classified = ttk.Frame(self)
        self.classified_canvas = tk.Canvas(self.classified, bg="#111820", highlightthickness=0)
        self.classified_canvas.pack(fill="both", expand=True)
        self.classified_canvas.bind("<Configure>", lambda _: self._render_classified())
        self.prediction = tk.StringVar(value="Waiting for matched classification frame")
        self.sent = tk.StringVar(value="No sort response sent")
        ttk.Label(self.classified, text="CONTINUOUS CLASSIFICATION (not transmitted)").pack(anchor="w")
        ttk.Label(self.classified, textvariable=self.prediction, width=85, anchor="w",
                  font=("TkDefaultFont", 13, "bold")).pack(fill="x")
        ttk.Label(self.classified, text="LAST ACTUAL SORT RESPONSE TO ESP32").pack(anchor="w")
        ttk.Label(self.classified, textvariable=self.sent, width=85, anchor="w",
                  font=("TkDefaultFont", 13, "bold")).pack(fill="x")
        self.gallery = ttk.Frame(self)
        self.gallery_canvas = tk.Canvas(self.gallery, highlightthickness=0)
        gallery_scroll = ttk.Scrollbar(self.gallery, orient="vertical", command=self.gallery_canvas.yview)
        self.gallery_canvas.configure(yscrollcommand=gallery_scroll.set)
        gallery_scroll.pack(side="right", fill="y")
        self.gallery_canvas.pack(fill="both", expand=True)
        self.tiles = ttk.Frame(self.gallery_canvas)
        self.tile_window = self.gallery_canvas.create_window((0, 0), anchor="nw", window=self.tiles)
        self.tiles.bind("<Configure>", lambda _: self.gallery_canvas.configure(
            scrollregion=self.gallery_canvas.bbox("all")))
        self.gallery_canvas.bind("<Configure>", lambda e: self.gallery_canvas.itemconfigure(
            self.tile_window, width=e.width))
        for col in range(3):
            self.tiles.columnconfigure(col, weight=1)
        self._switch()

    def _switch(self):
        self.live.pack_forget()
        self.gallery.pack_forget()
        self.classified.pack_forget()
        panel = {"Live": self.live, "Gallery": self.gallery,
                 "Classification stream": self.classified}[self.layout.get()]
        panel.pack(fill="both", expand=True)
        self.gallery_controls.pack_forget()
        if self.layout.get() == "Gallery":
            self.gallery_controls.pack(side="left")
        self.rows_key = None
        self._refresh_rows()
        if self.layout.get() == "Live":
            self._render_camera()
        elif self.layout.get() == "Classification stream":
            self._update_classified(self.state, self.frame is not None)

    def update_state(self, state, frame, frame_key, fresh=True):
        self.state = state
        self.frame = frame if fresh else None
        self.profile.set("Applied: " + str(state.get("profile_name") or "unknown"))
        self.summary.set(f"{state.get('result_number', 0)} responses · "
                         + ("Ready" if fresh and state.get("ready") else "Service unavailable / stale"))
        crop = state.get("active_crop")
        key = (frame_key, tuple(crop) if crop else None, fresh, self.frame is None)
        if self.layout.get() == "Live" and key != self.render_key:
            self.render_key = key
            self._render_camera()
        if self.layout.get() == "Classification stream":
            self._update_classified(state, fresh)
        self._refresh_rows()

    def _update_classified(self, state, fresh):
        frame = self.classified_stream.read_rgb() if fresh else None
        revision = self.classified_stream.frame_revision if frame is not None else None
        result = matched_preview(state, revision)
        # Hold the last matched pair during atomic publication races.
        if result and frame is not None:
            key = (state.get("boot_id"), revision)
            if key != self.classified_key:
                self.classified_frame, self.classified_result = frame, result
                self.classified_key = key
                self._render_classified()
            self.prediction.set(f'Class {result["class_id"]} — {result["label"]} | {result["latency_ms"]:.1f} ms | would send {result["output"]!r}')
        elif (not fresh or frame is None or
              (self.classified_key and self.classified_key[0] != state.get("boot_id"))):
            self.classified_frame = None
            self.classified_key = None
            self.classified_result = {}
            self.prediction.set("Waiting for matched classification frame")
            self._render_classified()
        self.sent.set(wire_caption(state.get("last_sort_reply")) if fresh else "Service unavailable; last output unverified")

    def _render_classified(self):
        canvas = self.classified_canvas
        canvas.delete("all")
        width, height = max(1, canvas.winfo_width()), max(1, canvas.winfo_height())
        if self.classified_frame is None:
            canvas.create_text(width//2, height//2, text="Waiting for classification stream", fill="white")
            return
        fh, fw = self.classified_frame.shape[:2]
        scale = min(width/fw, height/fh)
        w, h = max(1, int(fw*scale)), max(1, int(fh*scale))
        x, y = (width-w)//2, (height-h)//2
        self.classified_photo = ImageTk.PhotoImage(Image.fromarray(self.classified_frame).resize((w,h), Image.Resampling.BILINEAR))
        canvas.create_image(x,y,anchor="nw",image=self.classified_photo)
        details = self.classified_result.get("details", {})
        def box(bounds, color):
            if bounds:
                bx, by, bw, bh = bounds
                canvas.create_rectangle(x+bx*scale,y+by*scale,x+(bx+bw)*scale,y+(by+bh)*scale,outline=color,width=2)
        box(details.get("search_roi"), "#4be1f0")
        for bounds in details.get("foreground_bboxes", []):
            box(bounds, "#70e572" if self.classified_result.get("class_id") else "#ff6969")
        box(details.get("bbox"), "#70e572")

    def _render_camera(self):
        self.canvas.delete("all")
        width, height = max(1, self.canvas.winfo_width()), max(1, self.canvas.winfo_height())
        if self.frame is None:
            self.canvas.create_text(width // 2, height // 2, fill="white", text="Waiting for live camera")
            return
        fh, fw = self.frame.shape[:2]
        scale = min(width / fw, height / fh)
        w, h = max(1, int(fw * scale)), max(1, int(fh * scale))
        x, y = (width - w) // 2, (height - h) // 2
        self.live_photo = ImageTk.PhotoImage(Image.fromarray(self.frame).resize(
            (w, h), Image.Resampling.BILINEAR))
        self.canvas.create_image(x, y, anchor="nw", image=self.live_photo)
        crop = self.state.get("active_crop")
        if crop:
            bx, by, bw, bh = crop
            self.canvas.create_rectangle(x + bx*scale, y + by*scale, x + (bx+bw)*scale,
                                         y + (by+bh)*scale, outline="#4be1f0", width=2)
            self.crop_label.set(f"Active inference bounds: {bx}, {by}, {bw}, {bh} px")
        else:
            self.crop_label.set("Full-frame inference (no crop)")

    def _refresh_rows(self):
        rows = self.state.get("sort_history", [])[:int(self.count.get())]
        key = (self.state.get("boot_id"), self.layout.get(), self.count.get(), self.gallery_view.get(),
               tuple((row["number"], row.get("image_status"), row.get("image")) for row in rows))
        if key == self.rows_key:
            return
        self.rows_key = key
        if self.layout.get() == "Classification stream":
            return
        if self.layout.get() == "Live":
            self.table.delete(*self.table.get_children())
            for row in rows:
                self.table.insert("", "end", values=(event_time(row),
                    f"{row['class_id']} · {row['label']}", timing(row.get("inference_ms")),
                    timing(row.get("response_ms")), row.get("source", "")))
            return
        for child in self.tiles.winfo_children():
            child.destroy()
        active_photos = {}
        if not rows:
            ttk.Label(self.tiles, text="Waiting for completed classification requests").grid(row=0, column=0, columnspan=3, pady=24)
        for i, row in enumerate(rows):
            tile = ttk.LabelFrame(self.tiles, text=f"#{row['number']} · {event_time(row)}", padding=5)
            tile.grid(row=i//3, column=i%3, sticky="nsew", padx=5, pady=5)
            filename = row.get("image")
            photo_key = (filename, self.gallery_view.get())
            photo = self.photos.get(photo_key)
            if filename and Path(filename).name == filename:
                if photo is None:
                    try:
                        with Image.open(self.history_dir / filename) as image:
                            photo = ImageTk.PhotoImage(gallery_image(image, row, self.gallery_view.get()))
                    except (OSError, ValueError):
                        photo = None
                if photo is not None:
                    active_photos[photo_key] = photo
            if photo is not None:
                ttk.Label(tile, image=photo).pack()
            else:
                ttk.Label(tile, text="Image " + row.get("image_status", "unavailable"), width=25).pack(pady=24)
            ttk.Label(tile, text=f"{row['class_id']} · {row['label']} · {row.get('source', '')}").pack(anchor="w")
            ttk.Label(tile, text=f"Inference {timing(row.get('inference_ms'))} | response {timing(row.get('response_ms'))}").pack(anchor="w")
            ttk.Label(tile, text=decision_caption(row), wraplength=270).pack(anchor="w")
            ttk.Label(tile, text=geometry_caption(row, self.gallery_view.get()), wraplength=270).pack(anchor="w")
            ttk.Label(tile, text=str(row.get("profile_name", "")), wraplength=250).pack(anchor="w")
        self.photos = active_photos

#!/usr/bin/python3
"""View the operational classifier's most recent frame; no camera opened here."""
from pathlib import Path
import time
import tkinter as tk
from PIL import Image, ImageTk

path = Path("/run/small-item-classifier/remote-preview.jpg")
root = tk.Tk()
root.title("Operational camera preview (read-only)")
status = tk.Label(root, text="Waiting for classifier frames")
status.pack()
preview = tk.Label(root)
preview.pack()
last = None


def poll():
    global last
    try:
        stat = path.stat()
        age = time.time() - stat.st_mtime
        if age > 3:
            raise OSError("stale")
        if stat.st_mtime_ns != last:
            with Image.open(path) as frame:
                preview.image = ImageTk.PhotoImage(frame.copy())
            preview.configure(image=preview.image)
            last = stat.st_mtime_ns
        status.configure(text=f"Operational frame, {max(0, age):.2f} s old; live service feed")
    except OSError:
        preview.configure(image="")
        preview.image = None
        last = None
        status.configure(text="No recent operational frame (camera/service unavailable)")
    root.after(250, poll)


poll()
root.mainloop()

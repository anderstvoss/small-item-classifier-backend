"""Bounded, read-only (no transmitted bytes) USB diagnostic serial reader."""
from collections import deque
from pathlib import Path
import re
import threading

import serial

MAX_LINES = 100
MAX_LINE_BYTES = 512


class LineBuffer:
    """Incremental LF framing; bound even an unterminated input line."""
    def __init__(self):
        self.lines = deque(maxlen=MAX_LINES)
        self.pending = bytearray()
        self.truncated = False

    def feed(self, data):
        for byte in data:
            if byte == 10:
                line = self.pending.rstrip(b"\r").decode("utf-8", errors="replace")
                # Replace terminal control characters; never interpret escape codes.
                line = "".join(c if c.isprintable() or c == "\t" else "\ufffd" for c in line)
                self.lines.append(line + (" [truncated]" if self.truncated else ""))
                self.pending.clear()
                self.truncated = False
            elif len(self.pending) < MAX_LINE_BYTES:
                self.pending.append(byte)
            else:
                self.truncated = True


class USBSerialLog:
    def __init__(self, port, baud):
        if not 1 <= baud <= 4_000_000:
            raise ValueError("invalid serial log baud")
        self.port, self.baud = port, baud
        self.buffer = LineBuffer()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.status = "waiting"
        self.thread = threading.Thread(target=self.run, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=2)

    def snapshot(self, count):
        with self.lock:
            return {"status": self.status, "baud": self.baud,
                    "lines": list(self.buffer.lines)[-count:], "simulated": False}

    def run(self):
        while not self.stop.is_set():
            try:
                # Resolve on every reconnect so a stable by-id link can change tty.
                path = Path(self.port).resolve(strict=True)
                if not re.fullmatch(r"/dev/tty(?:USB|ACM)[0-9]+", str(path)):
                    raise ValueError("not a USB serial tty")
                # pyserial requires a read/write fd to configure the tty.
                # Do not call write; avoid intentionally asserting reset lines.
                connection = serial.Serial(port=None, baudrate=self.baud, timeout=0.2,
                                           exclusive=True)
                connection.dtr = False
                connection.rts = False
                connection.port = str(path)
                with connection:
                    with self.lock:
                        self.buffer = LineBuffer()
                        self.status = "connected"
                    while not self.stop.is_set():
                        data = connection.read(1024)
                        if data:
                            with self.lock:
                                self.buffer.feed(data)
            except (OSError, ValueError, serial.SerialException):
                with self.lock:
                    self.status = "disconnected"
                    self.buffer = LineBuffer()
                self.stop.wait(1)

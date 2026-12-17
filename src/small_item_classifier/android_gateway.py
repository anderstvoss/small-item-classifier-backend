"""Opt-in Ethernet and USB-loopback Android bridge; no hardware ownership."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import re
import select
import time

import cv2
import numpy as np

from .operational_control import MAX_MESSAGE, request_control
from .usb_serial_log import MAX_LINES, USBSerialLog

ACTIONS = frozenset(("get_active", "apply_profile", "set_mode", "set_queue_policy",
                     "enqueue_classes", "clear_queue", "set_fixed_class", "set_continuous",
                     "capture_image", "set_annotation", "submit_class", "set_lighting",
                     "set_showcase_preview"))
HISTORY_NAME = re.compile(r"sort-[a-f0-9]{12}-[0-9]+\.jpg\Z")


def read_state(root):
    state = json.loads((root / "operational-state.json").read_text())
    if time.time() - float(state["timestamp"]) > 5 or not state.get("ready"):
        raise ValueError("classifier unavailable or stale")
    return state


def render_frame(data, box, crop, label=None, source_size=None):
    """Draw only matched frame geometry. Historical JPEGs are downsampled."""
    if not box and not crop and not label:
        return data
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("invalid JPEG")
    h, w = img.shape[:2]
    fw, fh = source_size or (w, h)
    for rect, color in ((crop, (240, 225, 75)), (box, (114, 229, 112))):
        if rect and fw > 0 and fh > 0:
            x, y, bw, bh = rect
            cv2.rectangle(img, (int(x*w/fw), int(y*h/fh)),
                          (int((x+bw)*w/fw), int((y+bh)*h/fh)), color, 2)
    if label:
        cv2.putText(img, label[:80], (8, 24), cv2.FONT_HERSHEY_SIMPLEX,
                    0.6, (114, 229, 112), 2)
    ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 78])
    if not ok:
        raise ValueError("JPEG encode failed")
    return enc.tobytes()


def crop_history(data, crop, source_size=None):
    """Return the original history JPEG cropped to that sort's recorded ROI."""
    if crop is None:
        return data
    img = cv2.imdecode(np.frombuffer(data, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("invalid JPEG")
    h, w = img.shape[:2]
    fw, fh = source_size or (w, h)
    if fw <= 0 or fh <= 0 or len(crop) != 4:
        raise ValueError("invalid historical crop geometry")
    x, y, bw, bh = crop
    import math
    left = max(0, math.floor(x * w / fw))
    top = max(0, math.floor(y * h / fh))
    right = min(w, math.ceil((x + bw) * w / fw))
    bottom = min(h, math.ceil((y + bh) * h / fh))
    if right <= left or bottom <= top:
        raise ValueError("empty historical crop")
    ok, enc = cv2.imencode(".jpg", img[top:bottom, left:right],
                           [cv2.IMWRITE_JPEG_QUALITY, 85])
    if not ok:
        raise ValueError("JPEG encode failed")
    return enc.tobytes()


def preview(root, state):
    pending = (state.get("injection") or {}).get("pending")
    path = root / ("injection-preview.jpg" if pending else "remote-preview.jpg")
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if time.time() - stat.st_mtime > 3 and not pending:
            raise ValueError("camera frame stale")
        data = stream.read()
    result = state.get("developer_result") or {}
    if not pending and result.get("preview_revision") == stat.st_mtime_ns:
        return render_frame(data, (result.get("details") or {}).get("bbox"),
                            state.get("active_crop"),
                            f"Preview: {result.get('class_id')} {result.get('label', '')}")
    return render_frame(data, None, None if pending else state.get("active_crop"))


def handler(root, token, peer, dev=None, *, control=None, simulated=False, usb_no_token=False, serial_logs=None):
    if usb_no_token and peer != "127.0.0.1":
        raise ValueError("tokenless USB requires a loopback peer")
    control = control or (lambda message: request_control(message, str(root / "control.sock")))
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(4)

        def log_message(self, *args):
            pass

        def reply(self, status, data, kind="application/json"):
            if not isinstance(data, bytes):
                data = json.dumps(data, allow_nan=False).encode()
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            auth = self.headers.get("Authorization", "")
            token_ok = bool(token) and hmac.compare_digest(auth, "Bearer " + token)
            # Fixed, non-secret header blocks ordinary browser forms and cross-origin
            # requests (no CORS support). ADB authorization is the trust boundary.
            usb_ok = (usb_no_token and not auth and peer == "127.0.0.1"
                      and self.server.server_address[0] == "127.0.0.1"
                      and self.headers.get("X-SIC-USB") == "1"
                      and self.headers.get("Host") in ("127.0.0.1:8765",
                          f"127.0.0.1:{self.server.server_port}")
                      and not self.headers.get("Origin"))
            if self.client_address[0] != peer or not (token_ok or usb_ok):
                self.reply(403, {"ok": False, "error": "forbidden"})
                return False
            return True

        def do_GET(self):
            if not self.authorized():
                return
            try:
                if self.path == "/v1/serial-logs" or self.path.startswith("/v1/serial-logs?"):
                    match = re.fullmatch(r"/v1/serial-logs(?:\?lines=([0-9]{1,3}))?", self.path)
                    count = int(match.group(1) or 1) if match else 0
                    if not 1 <= count <= MAX_LINES:
                        self.reply(400, {"ok": False, "error": "lines must be 1–100"})
                        return
                    self.reply(200, serial_logs(count) if serial_logs else
                               {"status": "disabled", "baud": None, "lines": [], "simulated": simulated})
                    return
                if self.path == "/v1/capabilities":
                    self.reply(200, {"api_version": "1.1", "controls": sorted(ACTIONS),
                                     "serial_logs": True,
                                     "transport": "usb-adb" if peer == "127.0.0.1" else "ethernet",
                                     "development_api": dev is not None, "simulated": simulated,
                                     "usb_no_token": usb_no_token,
                                     "dev_schema": "/v1/dev/schema" if dev is not None else None})
                    return
                if self.path.startswith("/v1/dev/"):
                    if dev is None:
                        self.reply(404, {"ok": False, "error": "development API disabled"})
                        return
                    started = time.monotonic()
                    try:
                        data, kind = dev.get(self.path)
                        self.reply(200, data, kind)
                        dev.event("dev_read", True, time.monotonic()-started)
                    except Exception:
                        dev.event("dev_read", False, time.monotonic()-started)
                        self.reply(400, {"ok": False, "error": "invalid or unavailable development resource"})
                    return
                state = read_state(root)
                if self.path == "/v1/state":
                    self.reply(200, state)
                elif self.path == "/v1/preview":
                    self.reply(200, preview(root, state), "image/jpeg")
                elif self.path.startswith("/v1/history/"):
                    name, sep, query = self.path.removeprefix("/v1/history/").partition("?")
                    if sep and query != "view=crop":
                        self.reply(400, {"ok": False, "error": "unknown image view"})
                        return
                    row = next((r for r in state.get("sort_history", [])
                                if r.get("image") == name), None)
                    if not HISTORY_NAME.fullmatch(name) or row is None:
                        self.reply(404, {"ok": False, "error": "unknown image"})
                        return
                    data = (root / "sort-history" / name).read_bytes()
                    if sep:
                        image = crop_history(data, row.get("decision_crop"),
                                             row.get("decision_frame_size"))
                    else:
                        image = render_frame(data, row.get("decision_object"),
                                             row.get("decision_crop"),
                                             source_size=row.get("decision_frame_size"))
                    self.reply(200, image, "image/jpeg")
                else:
                    self.reply(404, {"ok": False, "error": "unknown endpoint"})
            except (OSError, ValueError, KeyError, TypeError) as exc:
                self.reply(503, {"ok": False, "error": str(exc)[:240]})

        def do_POST(self):
            if not self.authorized():
                return
            is_dev = self.path.startswith("/v1/dev/") and dev is not None
            if self.path != "/v1/control" and not is_dev:
                self.reply(404, {"ok": False, "error": "unknown endpoint"})
                return
            try:
                n = int(self.headers.get("Content-Length", "0"))
                limit = (2 * 1024 * 1024 + 4096 if is_dev and self.path == "/v1/dev/upload-model" else MAX_MESSAGE)
                if not 0 < n < limit:
                    raise ValueError("invalid control body size")
                message = json.loads(self.rfile.read(n))
                if is_dev:
                    started = time.monotonic()
                    try:
                        result = dev.post(self.path, message)
                        dev.event("dev_write", True, time.monotonic()-started)
                        self.reply(200, result)
                    except (ValueError, OSError, KeyError, TypeError) as exc:
                        dev.event("dev_write", False, time.monotonic()-started)
                        self.reply(400, {"ok": False, "error": str(exc)[:240]})
                    return
                if not isinstance(message, dict) or message.get("type") not in ACTIONS:
                    raise ValueError("unsupported action")
                if dev is not None and message["type"] == "apply_profile":
                    _, changed = dev.validate(message.get("profile"))
                    if changed and message.get("ack_class_map_change") is not True:
                        raise ValueError("confirm physical bin mapping before applying")
                started = time.monotonic()
                result = control(message)
                if dev is not None:
                    dev.event(message["type"], result["ok"], time.monotonic()-started)
                self.reply(200, result)
            except (OSError, ValueError, TypeError) as exc:
                self.reply(400, {"ok": False, "error": str(exc)[:240]})
    return Handler


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bind", default="10.77.0.2")
    parser.add_argument("--peer", default="10.77.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--dual-transport", action="store_true",
                        help="serve Ethernet and ADB reverse on loopback")
    parser.add_argument("--runtime", type=Path, default=Path("/run/small-item-classifier"))
    parser.add_argument("--enable-dev", action="store_true")
    parser.add_argument("--usb-no-token", action="store_true",
                        help="trust authorized ADB and local clients on the loopback listener")
    parser.add_argument("--dev-storage", type=Path, default=Path("/var/lib/small-item-classifier/android-dev"))
    parser.add_argument("--serial-log-port", default=os.environ.get("SIC_SERIAL_LOG_PORT", ""),
                        help="explicit ESP32 USB serial tty or /dev/serial/by-id link; empty disables")
    parser.add_argument("--serial-log-baud", type=int, default=os.environ.get("SIC_SERIAL_LOG_BAUD", "115200"))
    args = parser.parse_args()
    if not 1 <= args.serial_log_baud <= 4_000_000:
        parser.error("invalid serial log baud")
    token = os.environ.get("SIC_ANDROID_TOKEN", "")
    usb_only = args.usb_no_token and args.bind == "127.0.0.1" and not args.dual_transport
    if (token or not usb_only) and (len(token) < 32 or not token.isascii() or not token.isalnum()):
        parser.error("SIC_ANDROID_TOKEN must contain at least 32 ASCII alphanumeric characters")
    # Single client, bounded request timeout, no anonymous access or wildcard bind.
    if args.bind not in ("10.77.0.2", "127.0.0.1"):
        parser.error("bind must be direct Ethernet address or loopback for tests")
    if args.peer != ("127.0.0.1" if args.bind == "127.0.0.1" else "10.77.0.1"):
        parser.error("peer must match the selected point-to-point network")
    dev = None
    if args.enable_dev:
        from .android_dev import DevAPI
        dev = DevAPI(args.runtime, args.dev_storage, Path("/var/lib/small-item-classifier/datasets"))
    if args.usb_no_token and not (args.dual_transport or args.bind == "127.0.0.1"):
        parser.error("--usb-no-token requires a loopback listener")
    if args.dual_transport and (args.bind, args.peer) != ("10.77.0.2", "10.77.0.1"):
        parser.error("dual transport uses the standard Ethernet and loopback addresses")
    monitor = USBSerialLog(args.serial_log_port, args.serial_log_baud) if args.serial_log_port else None
    logs = monitor.snapshot if monitor else None
    if monitor:
        monitor.start()
    try:
        if args.dual_transport:
            serve_dual(args.runtime, token, args.port, dev, usb_no_token=args.usb_no_token, serial_logs=logs)
        else:
            with HTTPServer((args.bind, args.port), handler(args.runtime, token, args.peer, dev,
                            usb_no_token=args.usb_no_token, serial_logs=logs)) as server:
                server.serve_forever()
    finally:
        if monitor:
            monitor.close()


def serve_dual(root, token, port, dev, *, usb_no_token=False, serial_logs=None):
    """One serialized handler loop, shared dev state; USB works without eth0."""
    with HTTPServer(("127.0.0.1", port), handler(root, token, "127.0.0.1", dev, usb_no_token=usb_no_token, serial_logs=serial_logs)) as usb:
        ethernet = None
        retry = 0.0
        try:
            while True:
                if ethernet is None and time.monotonic() >= retry:
                    try:
                        ethernet = HTTPServer(("10.77.0.2", port),
                                              handler(root, token, "10.77.0.1", dev, serial_logs=serial_logs))
                    except OSError:
                        # Static Ethernet may not be configured or ready at boot.
                        retry = time.monotonic() + 5
                listeners = [usb] if ethernet is None else [usb, ethernet]
                readable, _, _ = select.select(listeners, [], [], 0.5)
                for server in readable:
                    server.handle_request()
        finally:
            if ethernet is not None:
                ethernet.server_close()


if __name__ == "__main__":
    main()

"""Desktop simulated appliance. Uses the real gateway, never opens hardware."""
import argparse
from copy import deepcopy
from http.server import HTTPServer
import json
import os
from pathlib import Path
import secrets
import select
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.request import Request, urlopen
import uuid

import cv2
import numpy as np

from .android_dev import DevAPI
from .android_gateway import handler
from .config import load_config
from .injectable import InjectionController, store_continuous, store_injection
from .lighting_control import LightingController
from .operational_control import publish_state
from .operational_profile import export_profile
from .production_history import ProductionHistory, active_crop, decision_metadata
from .runtime import classify_frame, make_classifier, publish_preview, validate_frame_geometry
from .types import Result

PORT = 8765
PACKAGE = "org.smallitem.operator"


class ADB:
    def __init__(self, executable=None):
        sdk = os.environ.get("ANDROID_SDK_ROOT") or os.environ.get("ANDROID_HOME")
        candidate = Path(sdk) / "platform-tools" / ("adb.exe" if os.name == "nt" else "adb") if sdk else None
        self.executable = executable or shutil.which("adb") or (
            str(candidate) if candidate and candidate.is_file() else None)
        if not self.executable:
            raise ValueError("Install Android platform-tools or specify --adb")

    def run(self, *args, timeout=30):
        result = subprocess.run([self.executable, *args], capture_output=True, text=True,
                                timeout=timeout, check=False)
        if result.returncode:
            raise RuntimeError((result.stderr or result.stdout or "ADB command failed").strip())
        return result.stdout.strip()

    def devices(self):
        return parse_devices(self.run("devices", "-l"))

    def connect(self, serial, apk=None, port=PORT):
        selected = next((d for d in self.devices() if d["serial"] == serial), None)
        if selected is None or selected["state"] != "device":
            raise ValueError("Select an authorized online device; unlock and authorize USB debugging")
        if ":" in serial or "_adb-tls-" in serial:
            raise ValueError("Select a USB-connected phone or local emulator, not network ADB")
        prefix = ("-s", serial)
        if apk is not None:
            apk = Path(apk).resolve()
            if not apk.is_file() or apk.suffix.lower() != ".apk":
                raise ValueError("Select an existing APK")
            try:
                self.run(*prefix, "install", "-r", str(apk), timeout=180)
            except RuntimeError as exc:
                if "INSTALL_FAILED_UPDATE_INCOMPATIBLE" in str(exc):
                    raise RuntimeError(
                        f"APK signing key mismatch. To replace the existing app and clear its settings, "
                        f"run adb -s {serial} uninstall {PACKAGE}, then retry. "
                        "Keep the same debug keystore for later builds."
                    ) from exc
                raise
        if not self.run(*prefix, "shell", "pm", "path", PACKAGE).startswith("package:"):
            raise ValueError("Android operator APK not installed")
        remote, local = "tcp:8765", f"tcp:{port}"
        mappings = [line.split()[-2:] for line in self.run(*prefix, "reverse", "--list").splitlines()]
        if any(m[0] == remote and m[1] != local for m in mappings if len(m) == 2):
            raise ValueError("Phone port 8765 has another mapping; remove it explicitly first")
        if [remote, local] not in mappings:
            self.run(*prefix, "reverse", "--no-rebind", remote, local)
        if [remote, local] not in [line.split()[-2:] for line in self.run(*prefix, "reverse", "--list").splitlines()]:
            raise ValueError("ADB reverse mapping could not be verified")
        self.run(*prefix, "shell", "am", "start", "-n", PACKAGE + "/.MainActivity")
        return "APK launched; Direct USB connects automatically"


def parse_devices(output):
    devices = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith(("List of devices", "*")):
            continue
        metadata = dict(p.split(":", 1) for p in parts[2:] if ":" in p)
        devices.append({"serial": parts[0], "state": parts[1], **metadata})
    return devices


class SimulatorDev(DevAPI):
    def __init__(self, sim):
        super().__init__(sim.root, sim.root / "dev", sim.datasets)
        self.sim = sim

    def active(self):
        return deepcopy(self.sim.profile)

    def health(self):
        result = super().health()
        result.update(simulated=True, hardware_connected=False)
        return result

    def post(self, route, message):
        if route == "/v1/dev/simulator":
            return self.sim.scenario(message)
        return super().post(route, message)

    def get(self, url):
        if url == "/v1/dev/simulator":
            return {"simulated": True, "auto": self.sim.auto, "fault": self.sim.fault,
                    "sorts": self.sim.number}, "application/json"
        result, kind = super().get(url)
        if url == "/v1/dev/schema":
            result["simulated"] = True
            result["routes"] = deepcopy(result["routes"])
            for method in ("GET", "POST"):
                result["routes"][method].append("/v1/dev/simulator")
        return result, kind


class Simulator:
    def __init__(self, root, token, *, auto=True):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.datasets = self.root / "datasets"
        self.datasets.mkdir(exist_ok=True)
        self.token = token
        self.boot_id = uuid.uuid4().hex[:12]
        config = load_config()
        config["camera"].update(backend="usb", width=640, height=480)
        config["serial"]["port"] = "SIMULATED"
        config["classifier"]["classes"] = [
            {"id": 1, "label": "Blue / Purple", "hue": 128, "hue_tolerance": 28},
            {"id": 2, "label": "Pink / Orange", "hue": 175, "hue_tolerance": 25},
            {"id": 3, "label": "Yellow", "hue": 30},
            {"id": 4, "label": "Green", "hue": 65},
        ]
        self.profile = export_profile(config, name="SIMULATED Sprinkles")
        self.classifier = make_classifier(config["classifier"], config["roi"])
        self.injection = InjectionController([1, 2, 3, 4], timeout_s=15, data_root=self.datasets)
        self.lights = LightingController(None, physical=False)
        self.lights.apply(config["lighting"])
        self.history = ProductionHistory(self.root / "sort-history", self.boot_id)
        self.number = 0
        self.index = 0
        self.auto = auto
        self.fault = ""
        self.last_sort = 0.0
        self.next_frame = 0.0
        self.lease_until = 0.0
        self.frame = self.synthetic()
        self.loaded = None
        self.last_result = None
        self.dev = SimulatorDev(self)
        self.stats = {"manual": {"saved": 0, "status": "idle"},
                      "continuous": {"saved": 0}, "annotation": {"saved": 0}}
        self.tick()

    def serial_logs(self, count):
        lines = ["[SIMULATED] ESP32 boot complete",
                 "[SIMULATED] UART initialized",
                 f"[SIMULATED] sort count={self.number}; mode={self.injection.mode}"]
        if self.fault:
            lines.append("[SIMULATED] fault: " + self.fault)
        return {"status": "connected", "baud": 115200,
                "lines": lines[-count:], "simulated": True}

    @property
    def config(self):
        return self.profile["config"]

    def synthetic(self):
        frame = np.full((480, 640, 3), 35, np.uint8)
        cv2.circle(frame, (320, 240), 214, (58, 58, 58), 10)
        colors = [(118, 60, 215), (245, 105, 120), (238, 219, 40), (70, 205, 95)]
        color = colors[self.index % len(colors)]
        cv2.ellipse(frame, (310 + (self.index % 5)*5, 240), (26, 9), -20, 0, 360, color, -1)
        return frame

    def infer(self, frame):
        return classify_frame(self.classifier, frame, self.config)

    def record(self, result, frame, source):
        self.number += 1
        row = {"number": self.number, "class_id": result.class_id, "label": result.label,
               "score": result.score, "inference_ms": result.latency_ms, "response_ms": result.latency_ms,
               "source": source, "timestamp": time.time(), "simulated": True,
               **decision_metadata(self.config, self.classifier, result, frame)}
        self.last_result = row
        self.history.record(row, frame)

    def complete(self, class_id, request, source="operator", **extra):
        label = next((c["label"] for c in self.config["classifier"]["classes"] if c["id"] == class_id), "UNKNOWN")
        result = Result(class_id, label, 1.0, 0.0, {"injected": True})
        self.record(result, request["frame"], source)
        (self.root / "injection-preview.jpg").unlink(missing_ok=True)
        if self.injection.annotation_enabled:
            store_injection(self.injection.directory, request["frame"], class_id, self.config,
                            request["id"], source=source, **extra,
                            trust_injected_labels=self.injection.trust_injected_labels,
                            capture_group=self.injection.capture_group)
            self.stats["annotation"]["saved"] += 1

    def sort(self):
        if self.fault:
            raise ValueError("simulated hardware unavailable")
        if self.injection.mode == "developer":
            raise ValueError("developer mode does not issue sort responses")
        if self.injection.mode == "injectable":
            decision, req = self.injection.begin(self.frame, self.number+1)
            if decision is None:
                publish_preview(self.frame, self.root / "injection-preview.jpg")
            else:
                self.complete(decision, req, req.get("source", "queued"))
        else:
            self.record(self.infer(self.frame), self.frame, "inference")
        self.index += 1
        self.last_sort = time.monotonic()

    def tick(self):
        now = time.monotonic()
        expired = self.injection.expire(now) if not self.fault else None
        if expired:
            self.complete(*expired, source="timeout")
        if not self.fault and self.injection.capture_due(now):
            store_continuous(self.injection.continuous_directory, self.frame)
            self.stats["continuous"]["saved"] += 1
            self.injection.mark_capture(now)
        if self.auto and not self.fault and self.injection.mode == "automated" and now-self.last_sort >= 2:
            self.sort()
        if now < self.next_frame:
            return
        self.next_frame = now + 0.3
        preview_result = None
        if not self.fault:
            self.frame = self.loaded.copy() if self.loaded is not None else self.synthetic()
            revision = publish_preview(self.frame, self.root / "remote-preview.jpg")
            if self.injection.mode == "developer" or now < self.lease_until:
                result = self.infer(self.frame)
                preview_result = {"class_id": result.class_id, "label": result.label,
                                  "details": result.details, "preview_revision": revision}
        state = {"ready": not bool(self.fault), "timestamp": time.time(), "boot_id": self.boot_id,
                 "simulated": True, "error": self.fault, "backend": self.config["classifier"]["backend"],
                 "profile_name": "SIMULATED · " + self.profile["name"].removeprefix("SIMULATED "),
                 "active_crop": active_crop(self.config, self.classifier),
                 "injection": {**self.injection.state(), "capture_stats": self.stats},
                 "led": self.lights.status(), "last_result": self.last_result,
                 "sort_history": self.history.state(), "developer_result": preview_result,
                 "showcase_preview": now < self.lease_until, "result_number": self.number}
        publish_state(self.root / "operational-state.json", state)

    def control(self, message):
        action = message.get("type")
        i = self.injection
        try:
            if action == "get_active":
                return {"ok": True, "profile": deepcopy(self.profile), "injection": i.state(),
                        "led": self.lights.status(), "simulated": True}
            if action == "apply_profile":
                profile, changed = self.dev.validate(message.get("profile"))
                if changed and message.get("ack_class_map_change") is not True:
                    raise ValueError("confirm class map change")
                config = profile["config"]
                if config["classifier"]["backend"] == "remote_vlm":
                    raise ValueError("network inference disabled in simulator")
                classifier = make_classifier(config["classifier"], config["roi"])
                validate_frame_geometry(classifier, self.frame, config)
                i.check_class_update(config["classifier"]["classes"])
                self.lights.apply(config["lighting"])
                i.update_classes(config["classifier"]["classes"])
                self.profile, self.classifier = profile, classifier
            elif action == "set_mode":
                i.set_mode(message.get("mode"))
                self.lease_until = 0
            elif action == "set_queue_policy":
                i.set_policy(message.get("policy"))
            elif action == "enqueue_classes":
                i.enqueue(message.get("classes"))
            elif action == "clear_queue":
                i.queue.clear()
            elif action == "set_fixed_class":
                i.set_fixed_class(message.get("enabled"), message.get("class_id"))
                if i.fixed_class is not None and i.pending:
                    self.complete(*i.answer(i.pending["id"], i.fixed_class), source="fixed")
            elif action == "submit_class":
                self.complete(*i.answer(message.get("request_id"), message.get("class_id")),
                              bbox=message.get("bbox"), object_id=message.get("object_id"))
            elif action == "set_annotation":
                i.set_annotation(message.get("enabled"), message.get("directory"),
                                 message.get("trust_injected_labels", False), message.get("capture_group", ""))
            elif action == "set_continuous":
                i.set_continuous(message.get("enabled"), message.get("directory"), message.get("interval_s"))
            elif action == "capture_image":
                directory = i.manual_capture_directory(message.get("directory"))
                path = store_continuous(directory, i.pending["frame"] if i.pending else self.frame)
                self.stats["manual"].update(status="saved", path=str(path), saved=self.stats["manual"]["saved"]+1)
            elif action == "set_lighting":
                self.lights.apply(message.get("lighting"), force=message.get("force") is True)
                self.config["lighting"] = deepcopy(message["lighting"])
            elif action == "set_showcase_preview":
                enabled = message.get("enabled")
                if type(enabled) is not bool or enabled and i.mode != "automated":
                    raise ValueError("showcase requires automated mode and boolean enabled")
                self.lease_until = time.monotonic()+15 if enabled else 0
            else:
                raise ValueError("unsupported command")
            self.next_frame = 0
            self.tick()
            return {"ok": True, "injection": i.state(), "led": self.lights.status(),
                    "profile_name": self.profile["name"], "persistent": False, "simulated": True}
        except (ValueError, OSError, TypeError, KeyError) as exc:
            return {"ok": False, "error": str(exc)[:240]}

    def scenario(self, message):
        action = message.get("action")
        if action == "sort":
            self.sort()
        elif action == "auto":
            if type(message.get("enabled")) is not bool:
                raise ValueError("enabled must be boolean")
            self.auto = message["enabled"]
        elif action == "fault":
            fault = message.get("fault", "")
            if fault not in ("", "camera disconnected", "UART timeout"):
                raise ValueError("unknown fault")
            self.fault = fault
            if fault:
                self.injection.cancel()
                (self.root / "injection-preview.jpg").unlink(missing_ok=True)
        elif action == "synthetic":
            self.loaded = None
        elif action == "image":
            # Remote callers cannot open arbitrary workstation paths; image
            # selection copies into the simulator's own dataset root.
            from .android_dev import safe_path, bounded_read
            path = safe_path(self.datasets, message.get("path"))
            if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                raise ValueError("select an image")
            image = cv2.imdecode(np.frombuffer(bounded_read(path), np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError("invalid image")
            self.loaded = cv2.cvtColor(cv2.resize(image, (640, 480)), cv2.COLOR_BGR2RGB)
        else:
            raise ValueError("unknown scenario")
        self.next_frame = 0
        self.tick()
        return {"ok": True, "simulated": True}


class Appliance:
    def __init__(self, sim, port=PORT, *, ethernet=False):
        self.sim = sim
        self.server = HTTPServer(("127.0.0.1", port), handler(sim.root, sim.token, "127.0.0.1", sim.dev,
                                                      control=sim.control, simulated=True, usb_no_token=True, serial_logs=sim.serial_logs))
        self.ethernet = None
        if ethernet:
            try:
                self.ethernet = HTTPServer(("10.77.0.2", self.server.server_port),
                    handler(sim.root, sim.token, "10.77.0.1", sim.dev, control=sim.control, simulated=True, serial_logs=sim.serial_logs))
            except OSError:
                self.server.server_close()
                raise
        self.server.timeout = 0.15
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.port = self.server.server_port
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            try:
                self.sim.tick()
            except Exception as exc:
                # Expose failure instead of silently terminating the HTTP server.
                self.sim.fault = "simulator error: " + type(exc).__name__
                self.sim.next_frame = 0
                self.sim.tick()
            servers = [self.server] + ([self.ethernet] if self.ethernet else [])
            ready, _, _ = select.select(servers, [], [], 0.15)
            for server in ready:
                server.handle_request()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=6)
        self.server.server_close()
        if self.ethernet:
            self.ethernet.server_close()
        self.sim.history.close()


def local_call(port, token, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = Request(f"http://127.0.0.1:{port}{path}", data=data,
                  headers={"Authorization": "Bearer "+token, "Content-Type": "application/json"})
    with urlopen(req, timeout=5) as result:
        return json.load(result)


def desktop(appliance, adb_path, apk):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    sim = appliance.sim
    root = tk.Tk()
    root.title("Small Item Classifier — SIMULATOR")
    root.geometry("800x480")
    serial = tk.StringVar()
    apk_var = tk.StringVar(value=str(apk or ""))
    status = tk.StringVar(value="Discover an Android device")
    state = tk.StringVar(value="")
    ttk.Label(root, text="SIMULATED APPLIANCE • no hardware connected").pack(pady=8)
    if appliance.ethernet is not None:
        ttk.Label(root, text="Ethernet token (not required for USB)").pack()
        token = ttk.Entry(root, width=70)
        token.insert(0, sim.token)
        token.configure(state="readonly")
        token.pack()
        ttk.Button(root, text="Copy Ethernet token", command=lambda: (
            root.clipboard_clear(), root.clipboard_append(sim.token))).pack()
    line = ttk.Frame(root)
    line.pack(fill="x", padx=12, pady=8)
    devices = ttk.Combobox(line, textvariable=serial, state="readonly", width=55)
    devices.pack(side="left", fill="x", expand=True)
    found = {}
    jobs = []
    def work(fn, done):
        if jobs:
            return
        def runner():
            try:
                result = (True, fn())
            except Exception as exc:
                result = (False, str(exc))
            jobs.append(result)
        jobs.append(None)
        threading.Thread(target=runner, daemon=True).start()
        def poll():
            if len(jobs) < 2:
                root.after(100, poll)
                return
            ok, value = jobs[-1]
            jobs.clear()
            if ok:
                done(value)
            else:
                status.set(value)
                messagebox.showerror("ADB", value)
        root.after(100, poll)
    def discover():
        def loaded(rows):
            found.clear()
            for row in rows:
                label = row["serial"]+" · "+row["state"]+" · "+row.get("model", "")
                found[label] = row["serial"]
            devices["values"] = list(found)
            if found:
                devices.current(0)
            status.set(f"{len(rows)} ADB device(s); authorize USB debugging if needed")
        work(lambda: ADB(adb_path).devices(), loaded)
    ttk.Button(line, text="Discover", command=discover).pack(side="left")
    line = ttk.Frame(root)
    line.pack(fill="x", padx=12)
    ttk.Entry(line, textvariable=apk_var).pack(side="left", fill="x", expand=True)
    ttk.Button(line, text="Browse APK", command=lambda: apk_var.set(
        filedialog.askopenfilename(filetypes=[("APK", "*.apk")]))).pack(side="left")
    def connect(install):
        chosen = found.get(serial.get())
        if not chosen:
            status.set("Select a discovered device")
            return
        selected_apk = apk_var.get() if install else None
        if install and not selected_apk:
            status.set("Select APK first")
            return
        work(lambda: ADB(adb_path).connect(chosen, selected_apk, appliance.port), status.set)
    line = ttk.Frame(root)
    line.pack(pady=8)
    ttk.Button(line, text="Install APK + connect", command=lambda: connect(True)).pack(side="left")
    ttk.Button(line, text="Connect installed app", command=lambda: connect(False)).pack(side="left")
    ttk.Label(root, textvariable=status, wraplength=740).pack()
    def scenario(action, **extra):
        try:
            local_call(appliance.port, sim.token, "/v1/dev/simulator", {"action": action, **extra})
        except Exception as exc:
            status.set(str(exc))
    line = ttk.Frame(root)
    line.pack(pady=8)
    for label, action, extra in (("Sort once", "sort", {}), ("Auto on", "auto", {"enabled": True}),
                                 ("Auto off", "auto", {"enabled": False}),
                                 ("Camera fault", "fault", {"fault": "camera disconnected"}),
                                 ("UART fault", "fault", {"fault": "UART timeout"}),
                                 ("Recover", "fault", {"fault": ""}),
                                 ("Synthetic", "synthetic", {})):
        ttk.Button(line, text=label, command=lambda a=action, e=extra: scenario(a, **e)).pack(side="left")
    def image():
        file = filedialog.askopenfilename(filetypes=[("Images", "*.png *.jpg *.jpeg")])
        if file:
            src = Path(file)
            if src.stat().st_size > 8*1024*1024:
                status.set("Image exceeds 8 MiB")
                return
            name = "input-"+uuid.uuid4().hex+src.suffix.lower()
            shutil.copyfile(src, sim.datasets/name)
            scenario("image", path=name)
    ttk.Button(root, text="Load camera image", command=image).pack()
    ttk.Label(root, textvariable=state, wraplength=740).pack(pady=8)
    ttk.Label(root, text="Phone: Direct USB connects automatically. Restore ADB mapping after unplug.").pack()
    def refresh():
        try:
            s = local_call(appliance.port, sim.token, "/v1/dev/simulator")
            state.set(f"Simulated sorts: {s['sorts']} | Auto: {s['auto']} | Fault: {s['fault'] or 'none'}")
        except Exception as exc:
            state.set(str(exc))
        root.after(1000, refresh)
    root.after(100, discover)
    root.after(500, refresh)
    root.mainloop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--adb", help="path to adb executable")
    parser.add_argument("--list", action="store_true", help="list ADB devices and exit")
    parser.add_argument("--serial", help="connect this authorized device on startup")
    parser.add_argument("--apk", type=Path)
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--ethernet", action="store_true", help="also listen on configured 10.77.0.2; phone uses 10.77.0.1")
    parser.add_argument("--data", type=Path, help="new or empty dedicated simulator directory")
    parser.add_argument("--manual", action="store_true", help="disable automatic sorting")
    parser.add_argument("--token", help="optional test token; generated by default")
    args = parser.parse_args()
    if args.list:
        print(json.dumps(ADB(args.adb).devices(), indent=2))
        return
    token = args.token or secrets.token_hex(32)
    if len(token) < 32 or not token.isascii() or not token.isalnum():
        parser.error("token must be at least 32 ASCII alphanumeric characters")
    with tempfile.TemporaryDirectory(prefix="sic-sim-") as temp:
        storage = args.data or Path(temp)
        if storage.exists() and any(storage.iterdir()):
            parser.error("simulator directory must be empty")
        sim = Simulator(storage, token, auto=not args.manual)
        appliance = Appliance(sim, args.port, ethernet=args.ethernet)
        try:
            print(f"SIMULATOR http://127.0.0.1:{appliance.port} (USB: no token)", flush=True)
            if args.ethernet or args.token:
                print(f"Ethernet/test token: {token}", flush=True)
            if args.serial:
                try:
                    print(ADB(args.adb).connect(args.serial, args.apk, appliance.port), flush=True)
                except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
                    parser.exit(1, f"Android deployment failed: {exc}\n")
            if args.headless:
                while True:
                    time.sleep(1)
            else:
                desktop(appliance, args.adb, args.apk)
        except KeyboardInterrupt:
            pass
        finally:
            appliance.close()


if __name__ == "__main__":
    main()

"""Headless serial-first appliance service with recoverable camera startup."""
import argparse
from copy import deepcopy
import hashlib
import json
import logging
import os
import socket
import sys
import time
import uuid
from pathlib import Path

import numpy as np

from .camera import FollowImageCamera, PiCamera, ReplayCamera, USBCamera, csi_options, usb_options
from .config import load_config
from .lighting import WS2812Ring
from .lighting_control import LightingController
from .illumination_guard import IlluminationFault, guarded_capture
from .operational_control import ControlServer, publish_state
from .operational_profile import import_profile, load_document, validate_hot_swap
from .color_profile import destination, routing_map_id
from .protocol import LineReader, PROTOCOL_VERSION, ProtocolError, decode, encode, result_message
from .byte_uart import encode_class, validate_classes
from .injectable import CaptureWriter, InjectionController, store_continuous, store_injection
from .types import Result
from .production_history import ProductionHistory, active_crop, decision_metadata
from .vision import HSVClassifier, crop

LOG = logging.getLogger("small_item_classifier")
STARTUP_RETRY_S = 5.0


def notify_systemd(message: str):
    addr = os.environ.get("NOTIFY_SOCKET")
    if not addr:
        return
    if addr.startswith("@"):
        addr = "\0" + addr[1:]
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
        sock.connect(addr)
        sock.sendall(message.encode())


def make_classifier(settings: dict, search_roi=None):
    backend = settings["backend"]
    if backend == "localized_hsv":
        from .localized_hsv import LocalizedHSVClassifier
        # Explicit profile regions take precedence; rule order does not control geometry.
        return LocalizedHSVClassifier(
            settings, search_roi=None if settings.get("region") is not None else search_roi
        )
    if backend == "auto_object_hsv":
        from .auto_object_hsv import AutoObjectHSVClassifier
        return AutoObjectHSVClassifier(settings, search_roi)
    if backend == "hsv":
        return HSVClassifier(settings)
    if backend == "classical":
        from .classical_model import ClassicalClassifier
        return ClassicalClassifier(settings)
    if backend == "onnx":
        from .onnx_backend import ONNXClassifier
        return ONNXClassifier(settings)
    if backend == "remote_vlm":
        from .remote_vlm import RemoteVLMClassifier
        return RemoteVLMClassifier(settings)
    raise ValueError(f"unsupported classifier backend: {backend}")


def validate_frame_geometry(classifier, frame, config):
    """Validate delivered RGB geometry without running inference."""
    if not isinstance(frame, np.ndarray) or frame.ndim != 3 or frame.shape[2] != 3 or (
            frame.dtype != np.uint8 or min(frame.shape[:2]) < 1):
        raise ValueError("camera must provide nonempty uint8 RGB frames")
    region = getattr(classifier, "region", None)
    if region is not None and region["reference_size"] != [frame.shape[1], frame.shape[0]]:
        raise ValueError("profile reference frame resolution differs from delivered frame")
    if config["classifier"]["backend"] in ("classical", "onnx"):
        reference = config["classifier"].get("model_reference_size")
        if reference is not None and reference != [frame.shape[1], frame.shape[0]]:
            raise ValueError("model reference frame resolution differs from delivered frame")
    crop(frame, active_crop(config, classifier))


def classify_frame(classifier, frame, config):
    validate_frame_geometry(classifier, frame, config)
    guard = config.get("foreground_guard")
    started = time.perf_counter()
    diagnostics = None
    if guard is not None:
        from .foreground_guard import inspect_foreground
        if [frame.shape[1], frame.shape[0]] != [config["camera"]["width"], config["camera"]["height"]]:
            raise ValueError("foreground guard reference resolution differs from delivered frame")
        reason, diagnostics = inspect_foreground(frame, config["roi"], guard)
        if reason:
            return Result(0, "UNKNOWN", 0.0, (time.perf_counter()-started)*1000,
                          {**diagnostics, "reason": reason})
    if config["classifier"]["backend"] in ("localized_hsv", "auto_object_hsv"):
        result = classifier.classify(frame)
    else:
        result = classifier.classify(crop(frame, config["roi"]))
    if diagnostics is None:
        return result
    return Result(result.class_id, result.label, result.score,
                  (time.perf_counter()-started)*1000, {**diagnostics, **result.details})


def synthetic_self_test(classifier, config: dict) -> dict:
    """No CSI camera needed; exercises the active classifier and ROI pathway."""
    width = int(config["camera"]["width"])
    height = int(config["camera"]["height"])
    sample = np.full((height, width, 3), 255, dtype=np.uint8)
    cx, cy = width // 2, height // 2
    side = max(12, min(width, height) // 10)
    sample[max(0, cy-side):cy+side, max(0, cx-side):cx+side] = (255, 0, 0)
    result = classify_frame(classifier, sample, config)
    red = next((c["id"] for c in config["classifier"]["classes"]
                if c["label"].lower() == "red"), None)
    deterministic = config["classifier"]["backend"] in ("hsv", "localized_hsv")
    accepted = (red == result.class_id) if deterministic and red is not None else (
        0 <= result.class_id <= 65535
    )
    return {"type": "self_test", "v": PROTOCOL_VERSION, "ok": bool(accepted),
            "class_id": result.class_id, "expected_class_id": red if deterministic else None,
            "backend": config["classifier"]["backend"]}


def class_map_id(config: dict) -> str:
    """Fingerprint only class IDs and labels; not unstable hue calibration."""
    entries = sorted(
        ((int(row["id"]), str(row["label"])) for row in config["classifier"]["classes"]),
        key=lambda pair: pair[0],
    )
    payload = json.dumps(entries, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def publish_preview(frame, path: Path) -> int:
    """Atomically publish a bounded-rate RGB snapshot; never open another camera."""
    import cv2

    temp = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        ok, encoded = cv2.imencode(".jpg", cv2.cvtColor(frame, cv2.COLOR_RGB2BGR),
                                  [cv2.IMWRITE_JPEG_QUALITY, 75])
        if not ok:
            raise OSError("JPEG encoding failed")
        temp.write_bytes(encoded.tobytes())
        temp.chmod(0o640)
        revision = temp.stat().st_mtime_ns
        os.replace(temp, path)
        return revision
    finally:
        temp.unlink(missing_ok=True)


def run(config: dict, image: str | None, once: bool, port: str | None,
        profile: dict | None = None, active_name: str | None = None, *, follow_image=False):
    route_id = routing_map_id(profile) if profile is not None else None
    byte_mode = config["serial"].get("protocol", "byte") == "byte"
    if follow_image and (not sys.platform.startswith("linux") or not image or once
                         or not port or not str(port).startswith("/dev/pts/") or not byte_mode):
        raise ValueError("--follow-image requires Linux, --image, byte UART and a PTY --port")
    if byte_mode:
        validate_classes(config["classifier"]["classes"])
    ready_file = os.environ.get("SIC_READY_FILE")
    preview_setting = os.environ.get("SIC_PREVIEW_FILE")
    preview_file = Path(preview_setting) if preview_setting else None
    state_setting = os.environ.get("SIC_STATE_FILE")
    state_file = Path(state_setting) if state_setting else None
    control_setting = os.environ.get("SIC_CONTROL_SOCKET")
    preview_fps = max(1, min(30, float(os.environ.get("SIC_PREVIEW_FPS", "20"))))
    preview_period = 1.0 / preview_fps
    profile_name = active_name or (profile.get("name", "Color sorting") if profile else "Machine config")
    frame_number = 0
    result_number = 0
    last_result = None
    last_sort_reply = None
    preview_result = None
    classification_result = None
    classification_file = preview_file.with_name('classification-preview.jpg') if preview_file else None
    next_developer = 0.0
    stream_until = 0.0
    showcase_until = 0.0  # Opt-in lease; never changes the UART execution mode.
    developer_period = 0.2  # At most five preview classifications per second.
    injections = InjectionController(
        [c["id"] for c in config["classifier"]["classes"]],
        timeout_s=float(os.environ.get("SIC_INJECTION_TIMEOUT_S", "2")),
        **({"data_root": Path(image).resolve().parent / "datasets"} if follow_image else {}),
    )
    injection_preview = (preview_file.with_name("injection-preview.jpg")
                         if preview_file is not None else None)

    writer = None
    history = None

    def report_state(ready, error=""):
        if state_file is not None:
            try:
                publish_state(state_file, {
                    "boot_id": boot_id, "timestamp": time.time(), "ready": bool(ready),
                    "package_dir": str(Path(__file__).resolve().parent),
                    "error": error, "profile_name": profile_name,
                    "active_profile_digest": hashlib.sha256(json.dumps({
                        "format": "sic-profile-v1", "name": profile_name,
                        "config": config, "color_sort": profile,
                    }, sort_keys=True, default=str).encode()).hexdigest(),
                    "backend": config["classifier"]["backend"],
                    "class_map_id": class_map_id(config),
                    "routing_map_id": route_id, "frame_number": frame_number,
                    "result_number": result_number, "last_result": last_result,
                    "developer_result": preview_result if (injections.mode == "developer" or
                        (injections.mode == "automated" and time.monotonic() < showcase_until)) else None,
                    "showcase_preview": injections.mode == "automated" and time.monotonic() < showcase_until,
                    "classification_preview": classification_result if injections.mode == "automated" else None,
                    "last_sort_reply": last_sort_reply,
                    "active_crop": active_crop(config, classifier),
                    "sort_history": history.state() if history is not None else [],
                    "injection": {**injections.state(),
                                   "capture_stats": writer.state() if writer is not None else {}},
                    "led": lights.status(),
                })
            except (OSError, ValueError, TypeError):
                LOG.warning("operational state publication unavailable", exc_info=True)

    def remember_result(result, seq=None, *, frame=None, started=None, wire=None):
        nonlocal last_result, result_number, last_sort_reply
        result_number += 1
        if wire is not None:
            last_sort_reply = {"timestamp": time.time(), "output": wire,
                               "class_id": result.class_id, "label": result.label}
        last_result = {
            "number": result_number, "timestamp": time.time(), "seq": seq,
            "class_id": result.class_id, "label": result.label,
            "score": round(result.score, 4), "latency_ms": round(result.latency_ms, 2),
            "details": json.loads(json.dumps(result.details, default=str)),
            "bin_id": destination(profile, result.class_id)["id"] if profile else None,
        }
        if history is not None:
            row = {key: value for key, value in last_result.items() if key != "details"}
            row.update(profile_name=profile_name,
                       source=result.details.get("source", "inference") if result.details.get("injected") else "inference",
                       inference_ms=None if result.details.get("injected") else row["latency_ms"],
                       response_ms=round((time.monotonic() - started) * 1000, 2) if started is not None else None,
                       profile_revision=hashlib.sha256(json.dumps(
                           {"config": config, "routing": profile}, sort_keys=True,
                           separators=(",", ":")).encode()).hexdigest())
            row.update(decision_metadata(config, classifier, result, frame))
            history.record(row, frame)
        report_state(True)

    def refresh_preview(frame):
        nonlocal frame_number
        frame_number += 1
        if preview_file is not None:
            try:
                return publish_preview(frame, preview_file)
            except Exception:
                LOG.warning("remote preview unavailable", exc_info=True)
        return None

    def clear_preview():
        if state_file is not None:
            try:
                state_file.unlink(missing_ok=True)
            except OSError:
                pass
        if classification_file is not None:
            try:
                classification_file.unlink(missing_ok=True)
            except OSError:
                LOG.warning("could not clear classification preview", exc_info=True)
        if preview_file is not None:
            try:
                preview_file.unlink(missing_ok=True)
            except OSError:
                LOG.warning("could not clear remote preview", exc_info=True)

    def set_health_marker(ready: bool) -> None:
        """Systemd updater health: present only after actual camera initialization."""
        if not ready_file:
            return
        path = Path(ready_file)
        if not ready:
            path.unlink(missing_ok=True)
            return
        payload = {"ready": True, "pid": os.getpid(), "boot_id": boot_id}
        temporary = path.with_name(f".{path.name}.{os.getpid()}")
        temporary.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(temporary, path)


    def with_route(message: dict, class_id: int | None = None) -> dict:
        if profile is not None:
            message["routing_map_id"] = route_id
            if class_id is not None:
                message["bin_id"] = destination(profile, class_id)["id"]
        return message

    if once:
        if not image:
            raise ValueError("--once requires --image")
        camera = ReplayCamera(image)
        try:
            classifier = make_classifier(config["classifier"], search_roi=config["roi"])
            result = classify_frame(classifier, camera.capture(), config)
            print(json.dumps(with_route(result_message(0, result), result.class_id)))
            return 0
        finally:
            camera.close()

    # IMPORTANT: open UART before the camera. Startup errors can reach the MCU.
    import serial
    serial_cfg = config["serial"]
    boot_id = uuid.uuid4().hex[:12]
    set_health_marker(False)
    clear_preview()
    mapping = class_map_id(config)
    camera = None
    classifier = None
    lights = LightingController(lambda pixels: WS2812Ring(pixel_count=pixels),
                                physical=not bool(image))
    last_error = ""
    next_retry = 0.0
    previous_heartbeat = time.monotonic()
    next_preview = time.monotonic()

    def handle_control(request):
        nonlocal config, classifier, profile, route_id, mapping, profile_name, last_error
        nonlocal preview_result, classification_result, next_developer, stream_until, showcase_until
        action = request.get("type")
        if action == "set_showcase_preview":
            enabled = request.get("enabled")
            if type(enabled) is not bool:
                raise ValueError("showcase enabled must be boolean")
            if enabled and injections.mode != "automated":
                raise ValueError("showcase preview requires automated mode")
            showcase_until = time.monotonic() + 15 if enabled else 0.0
            return {"ok": True, "lease_s": 15 if enabled else 0}
        if action == "get_active":
            return {"ok": True, "profile": {
                "format": "sic-profile-v1", "name": profile_name,
                "config": deepcopy(config), "color_sort": deepcopy(profile),
                **({"model_training_roi": deepcopy(config["roi"])}
                   if config["classifier"]["backend"] in ("onnx", "classical") else {})},
                "injection": injections.state(), "led": lights.status()}
        if action == "classification_stream_lease":
            if config["classifier"]["backend"] == "remote_vlm":
                raise ValueError("continuous classification is available only for local backends")
            stream_until = time.monotonic() + 5.0
            return {"ok": True}
        if action == "set_mode":
            result = injections.set_mode(request.get("mode"))
            showcase_until = stream_until = 0.0
            preview_result = classification_result = None
            next_developer = 0.0
            report_state(classifier is not None)
            return {"ok": True, "injection": result}
        if action == "set_queue_policy":
            state = injections.set_policy(request.get("policy"))
            report_state(classifier is not None)
            return {"ok": True, "injection": state}
        if action == "enqueue_classes":
            state = injections.enqueue(request.get("classes"))
            report_state(classifier is not None)
            return {"ok": True, "injection": state}
        if action == "clear_queue":
            injections.queue.clear()
            report_state(classifier is not None)
            return {"ok": True, "injection": injections.state()}
        if action == "set_fixed_class":
            injections.set_fixed_class(request.get("enabled"), request.get("class_id"))
            if injections.fixed_class is not None and injections.pending is not None:
                decision, pending = injections.answer(injections.pending["id"], injections.fixed_class)
                complete_injection(decision, pending, source="fixed")
            report_state(classifier is not None)
            return {"ok": True, "injection": injections.state()}
        if action == "set_continuous":
            result = injections.set_continuous(request.get("enabled"), request.get("directory"),
                                               request.get("interval_s"))
            report_state(classifier is not None)
            return {"ok": True, "injection": result}
        if action == "capture_image":
            directory = injections.manual_capture_directory(request.get("directory"))
            if classifier is None or camera is None or writer is None:
                raise ValueError("camera is not ready")
            if writer.state()["manual"]["status"] == "pending":
                raise ValueError("a manual capture is already pending")
            # When an MCU request is pending, save the exact frame shown in
            # the operator preview. Never consume or answer that request.
            frame = (injections.pending["frame"] if injections.pending is not None
                     else camera.capture())
            request_id = writer.submit_manual(directory, frame)
            report_state(True)
            return {"ok": True, "request_id": request_id}
        if action == "set_annotation":
            result = injections.set_annotation(request.get("enabled"), request.get("directory"),
                                               request.get("trust_injected_labels", False),
                                               request.get("capture_group", ""))
            report_state(classifier is not None)
            return {"ok": True, "injection": result}
        if action == "submit_class":
            decision, pending = injections.answer(request.get("request_id"),
                                                   request.get("class_id"))
            complete_injection(decision, pending, bbox=request.get("bbox"),
                               object_id=request.get("object_id"), source="operator")
            return {"ok": True, "injection": injections.state()}
        if action == "set_lighting":
            if classifier is None:
                raise ValueError("classifier is not ready")
            light = deepcopy(request.get("lighting"))
            try:
                lights.apply(light, force=request.get("force") is True)
            except Exception:
                report_state(True)
                raise
            config["lighting"] = light
            preview_result = classification_result = None
            report_state(True)
            return {"ok": True, "lighting": deepcopy(light), "led": lights.status()}
        if action != "apply_profile":
            raise ValueError("unknown operational control command")
        if classifier is None:
            raise ValueError("classifier is not ready")
        candidate, routing, name = import_profile(request.get("profile"), config)
        candidate = validate_hot_swap(config, candidate, routing)
        if (candidate["classifier"]["backend"] in ("onnx", "classical") and
                candidate["classifier"].get("model") == config["classifier"].get("model") and
                candidate["roi"] != config["roi"]):
            raise ValueError("model crop changed; retrain before activation")
        if byte_mode:
            validate_classes(candidate["classifier"]["classes"])
            old_map = sorted((row["id"], row["label"]) for row in config["classifier"]["classes"])
            new_map = sorted((row["id"], row["label"]) for row in candidate["classifier"]["classes"])
            if old_map != new_map and request.get("ack_class_map_change") is not True:
                raise ValueError("Confirm physical ESP32 bin mapping before changing class IDs or labels")
        # Fully construct candidate before touching the working classifier.
        proposed = make_classifier(candidate["classifier"], search_roi=candidate["roi"])
        injections.check_class_update(candidate["classifier"]["classes"])
        validate_frame_geometry(proposed, camera.capture(), candidate)
        if candidate["lighting"] != config["lighting"]:
            try:
                lights.apply(candidate["lighting"])
                lights.wait_settled(sleeper=time.sleep)
            except Exception:
                report_state(True)
                raise
        injections.update_classes(candidate["classifier"]["classes"])
        config, classifier, profile = candidate, proposed, routing
        preview_result = classification_result = None
        next_developer = 0.0
        profile_name = name
        mapping = class_map_id(config)
        route_id = routing_map_id(profile) if profile else None
        last_error = ""
        report_state(True)
        return {"ok": True, "class_map_id": mapping, "routing_map_id": route_id,
                "profile_name": profile_name, "persistent": False}
    with serial.Serial(port or serial_cfg["port"], baudrate=serial_cfg["baud"],
                       timeout=0.02, write_timeout=1.0) as uart:
        control = ControlServer(control_setting) if control_setting else None
        writer = CaptureWriter()
        if state_file is not None:
            history = ProductionHistory(state_file.parent / "sort-history", boot_id)
        def send(data):
            if not byte_mode:
                uart.write(encode(data))

        def sort_error(error=None):
            nonlocal last_sort_reply
            uart.write(b"E")
            last_sort_reply = {"timestamp": time.time(), "output": "E", "label": "Error"}
            report_state(classifier is not None, last_error if error is None else error)

        def complete_injection(decision, request, *, bbox=None, object_id=None, source=None):
            origin = source or request.get("source", "operator")
            label = next((row["label"] for row in config["classifier"]["classes"]
                          if row["id"] == decision), "UNKNOWN")
            result = Result(decision, label, 1.0, 0.0,
                            {"injected": True, "source": origin})
            if byte_mode:
                wire = encode_class(decision)
                uart.write(wire)
                wire = wire.decode("ascii")
            else:
                reply = result_message(request["seq"], result)
                reply["boot_id"] = boot_id
                reply["class_map_id"] = mapping
                wire = with_route(reply, decision)
                send(wire)
            # UART response already committed; diagnostics/storage must not
            # turn a successful transaction into another error response.
            try:
                remember_result(result, request["seq"], frame=request["frame"],
                                started=request.get("response_started"), wire=wire)
            except Exception:
                LOG.exception("injection result history failed after UART reply")
            try:
                if injections.annotation_enabled:
                    if not writer.submit("annotation", store_injection, injections.directory,
                                         request["frame"], decision, deepcopy(config), request["id"],
                                         bbox=bbox, object_id=object_id, source=origin,
                                         trust_injected_labels=injections.trust_injected_labels,
                                         capture_group=injections.capture_group):
                        LOG.warning("annotation dropped; UART response already delivered")
            except Exception:
                LOG.exception("injection capture submission failed after UART reply")
            finally:
                clear_injection_preview()

        def clear_injection_preview():
            if injection_preview is not None:
                try:
                    injection_preview.unlink(missing_ok=True)
                except OSError:
                    LOG.warning("could not clear injection preview", exc_info=True)

        def cancel_injection():
            injections.cancel()
            clear_injection_preview()
            report_state(classifier is not None, last_error)

        def prepare_lit_capture():
            # Restore the committed color immediately before actual sorting.
            if lights.physical and lights.settings and lights.settings["enabled"]:
                if not lights.refresh(force=True):
                    raise RuntimeError("LED SPI refresh failed: " + lights.last_error)
            lights.wait_settled(sleeper=time.sleep)
            return guarded_capture(camera, lights, config["camera"].get("illumination_guard"),
                                   sleeper=time.sleep)

        def start_injection(seq=None):
            started = time.monotonic()
            frame = prepare_lit_capture()
            decision, request = injections.begin(frame, seq)
            request["response_started"] = started
            if decision is None:
                if injection_preview is not None:
                    publish_preview(frame, injection_preview)
                report_state(True)
            else:
                complete_injection(decision, request)

        def teardown():
            nonlocal camera, classifier, preview_result, classification_result
            preview_result = classification_result = None
            set_health_marker(False)
            clear_preview()
            try:
                if camera is not None:
                    camera.close()
            finally:
                camera = None
                classifier = None
                try:
                    lights.shutdown()  # Software shutdown: send black and release SPI.
                except Exception:
                    LOG.exception("LED ring shutdown failed")

        def initialize():
            nonlocal camera, classifier, last_error
            try:
                # Set illumination before opening Picamera2 or capturing frames.
                # Recorded-image runs and desktop tests never open Pi SPI.
                light = config["lighting"]
                lights.apply(light)
                if light["enabled"] and not image:
                    time.sleep(light["settle_ms"] / 1000.0)
                if image:
                    camera = FollowImageCamera(image) if follow_image else ReplayCamera(image)
                elif config["camera"].get("backend", "picamera2") == "usb":
                    camera = USBCamera(**usb_options(config["camera"]))
                else:
                    camera = PiCamera(**csi_options(config["camera"]))
                classifier = make_classifier(config["classifier"], search_roi=config["roi"])
                frame = camera.capture()  # Camera must respond before READY.
                validate_frame_geometry(classifier, frame, config)
                refresh_preview(frame)
                last_error = ""
                send(with_route({"type": "ready", "v": PROTOCOL_VERSION,
                      "boot_id": boot_id, "class_map_id": mapping}))
                set_health_marker(True)
                notify_systemd("READY=1\nSTATUS=Camera, classifier and UART operational")
                LOG.info("classifier ready backend=%s", config["classifier"]["backend"])
                report_state(True)
                return True
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"[:120]
                LOG.exception("camera/classifier startup failed; will retry")
                try:
                    teardown()
                except Exception:
                    LOG.exception("camera teardown failed")
                report_state(False, last_error)
                send({"type": "error", "v": PROTOCOL_VERSION,
                      "code": "initialization_failed", "detail": last_error})
                notify_systemd("STATUS=Classifier initialization failed; UART diagnostics active")
                return False

        # systemd service is operational when its diagnostic UART is live,
        # even if the camera is absent. Pi READY is a separate protocol state.
        notify_systemd("READY=1\nSTATUS=UART initialized; waiting for camera")
        send({"type": "initializing", "v": PROTOCOL_VERSION,
              "boot_id": boot_id, "state": "camera_starting"})
        reader = LineReader()
        try:
            while True:
                if control is not None:
                    control.poll(handle_control)
                expired = injections.expire()
                if expired is not None:
                    decision, request = expired
                    complete_injection(decision, request, source="timeout")
                now = time.monotonic()
                if classifier is None and now >= next_retry:
                    if not initialize():
                        next_retry = now + STARTUP_RETRY_S

                # Restore the committed LED color even without GUI or MCU requests.
                if classifier is not None:
                    previous_led_error = lights.last_error
                    lights.refresh()
                    if lights.last_error != previous_led_error:
                        report_state(True, last_error)

                # Service-owned camera preview, independent of MCU classify commands.
                # Latest-frame JPEG in /run (tmpfs) drops intermediates; no GUI access to CSI.
                showcase_active = injections.mode == "automated" and now < showcase_until
                developer_due = ((injections.mode == "developer" or
                                  (showcase_active and not uart.in_waiting))
                                 and now >= next_developer)
                classification_due = (injections.mode == "automated" and classification_file is not None
                                      and now < stream_until and now >= next_developer
                                      and config["classifier"]["backend"] != "remote_vlm"
                                      and not uart.in_waiting)
                continuous_due = injections.capture_due(now)
                live_preview_due = (preview_file is not None and now >= next_preview
                                    and injections.mode != "developer" and not showcase_active)
                if classifier is not None and (live_preview_due or developer_due or classification_due or continuous_due):
                    try:
                        if developer_due:
                            lights.wait_settled(sleeper=time.sleep)
                        frame = camera.capture()
                        preview_revision = refresh_preview(frame)
                        if continuous_due:
                            injections.mark_capture(time.monotonic())
                            writer.submit("continuous", store_continuous,
                                          injections.continuous_directory, frame.copy())
                    except Exception as exc:
                        last_error = f"camera_failure: {exc}"[:120]
                        LOG.exception("preview camera capture failed")
                        teardown()
                        next_retry = now + STARTUP_RETRY_S
                        send({"type": "error", "v": PROTOCOL_VERSION,
                              "code": "camera_failure", "detail": last_error})
                        report_state(False, last_error)
                    next_preview = time.monotonic() + preview_period
                    if (developer_due or classification_due) and classifier is not None:
                        # Same original RGB frame and production inference path.
                        # Never send a class or consume injections during preview.
                        try:
                            result = classify_frame(classifier, frame, config)
                            output = (encode_class(result.class_id).decode("ascii") if byte_mode
                                      else with_route(result_message(None, result), result.class_id))
                            row = {
                                "timestamp": time.time(), "frame_number": frame_number,
                                "preview_revision": preview_revision,
                                "class_id": result.class_id, "label": result.label,
                                "score": round(result.score, 4),
                                "latency_ms": round(result.latency_ms, 2),
                                "details": {"search_roi": active_crop(config, classifier),
                                            **json.loads(json.dumps(result.details, default=str))},
                                "output": output, "protocol": "byte" if byte_mode else "json",
                            }
                            if developer_due:
                                preview_result = row
                            if classification_due:
                                classification_result = {**row, "preview_revision": publish_preview(frame, classification_file)}
                        except Exception as exc:
                            LOG.exception("preview classification failed")
                            error_row = {"timestamp": time.time(), "error": str(exc)[:200]}
                            if developer_due:
                                preview_result = error_row
                            if classification_due:
                                classification_result = error_row
                        next_developer = time.monotonic() + (0.5 if showcase_active else developer_period)
                        report_state(True, last_error)

                if now - previous_heartbeat >= serial_cfg["heartbeat_s"]:
                    # A heartbeat confirms both camera and classifier are healthy.
                    if classifier is not None:
                        try:
                            if preview_file is None:
                                camera.capture()  # health probe without a live preview
                        except Exception as exc:
                            last_error = f"camera_failure: {exc}"[:120]
                            LOG.exception("camera health check failed")
                            teardown()
                            next_retry = now + STARTUP_RETRY_S
                            report_state(False, last_error)
                            send({"type": "error", "v": PROTOCOL_VERSION,
                                  "code": "camera_failure", "detail": last_error})
                    if classifier is not None:
                        send(with_route({"type": "heartbeat", "v": PROTOCOL_VERSION,
                              "boot_id": boot_id, "class_map_id": mapping,
                              "state": "ready"}))
                    else:
                        send({"type": "initializing", "v": PROTOCOL_VERSION,
                              "boot_id": boot_id, "state": "retrying"})
                    report_state(classifier is not None, last_error)
                    notify_systemd("WATCHDOG=1")
                    previous_heartbeat = now

                if byte_mode:
                    command = uart.read(1)
                    if command == b"P":
                        uart.write(b"K" if classifier is not None else b"E")
                    elif command == b"C":
                        if injections.mode == "developer":
                            sort_error()  # Explicit error, never a sorting class.
                            continue
                        if injections.pending is not None:
                            # An overlapping C is invalid on the existing one-request
                            # wire. Once E is sent, no old injection may emit a digit.
                            cancel_injection()
                            sort_error()
                            continue
                        if classifier is None:
                            sort_error()
                            continue
                        if injections.mode == "injectable":
                            try:
                                start_injection()
                            except Exception:
                                LOG.exception("injection capture failed")
                                cancel_injection()
                                sort_error()
                            continue
                        started = time.monotonic()
                        try:
                            frame = prepare_lit_capture()
                            result = classify_frame(classifier, frame, config)
                            reply = encode_class(result.class_id)
                        except IlluminationFault as exc:
                            LOG.warning("Sorting blocked by illumination guard: %s", exc)
                            sort_error(f"illumination_fault: {exc}")
                            continue
                        except Exception as exc:
                            LOG.exception("byte UART classification failed")
                            last_error = f"classifier_failure: {exc}"[:120]
                            teardown()
                            next_retry = time.monotonic() + STARTUP_RETRY_S
                            report_state(False, last_error)
                            sort_error()
                            continue
                        uart.write(reply)
                        remember_result(result, frame=frame, started=started, wire=reply.decode("ascii"))
                    # Ignore unexpected bytes. No unsolicited messages in byte mode.
                    continue

                line = reader.read(uart)
                if line is None:
                    continue
                try:
                    request = decode(line)
                except ProtocolError as exc:
                    LOG.warning("invalid UART message: %s", exc)
                    send({"type": "error", "v": PROTOCOL_VERSION, "code": "bad_request"})
                    continue
                seq = request.get("seq")
                kind = request["type"]
                if kind == "hello":
                    if classifier is not None:
                        send(with_route({"type": "ready", "seq": seq, "v": PROTOCOL_VERSION,
                              "boot_id": boot_id, "class_map_id": mapping}))
                    else:
                        send({"type": "initializing", "v": PROTOCOL_VERSION,
                              "seq": seq, "boot_id": boot_id, "state": "retrying"})
                elif kind == "ping":
                    send({"type": "pong", "v": PROTOCOL_VERSION, "seq": seq})
                elif kind == "status":
                    send(with_route({"type": "status", "v": PROTOCOL_VERSION, "seq": seq,
                          "boot_id": boot_id, "ready": classifier is not None,
                          "backend": config["classifier"]["backend"],
                     "active_crop": active_crop(config, classifier),
                     "sort_history": history.state() if history is not None else [], "error": last_error,
                          "class_map_id": mapping}))
                elif kind == "self_test":
                    try:
                        model = classifier if classifier is not None else make_classifier(
                            config["classifier"], search_roi=config["roi"]
                        )
                        response = synthetic_self_test(model, config)
                        response["seq"] = seq
                        send(response)
                    except Exception as exc:
                        send({"type": "error", "v": PROTOCOL_VERSION, "seq": seq,
                              "code": "self_test_failed", "detail": str(exc)[:120]})
                elif kind == "classify":
                    if injections.mode == "developer":
                        send({"type": "error", "v": PROTOCOL_VERSION,
                              "seq": seq, "code": "developer_mode"})
                        continue
                    if injections.pending is not None:
                        send({"type": "error", "v": PROTOCOL_VERSION,
                              "seq": seq, "code": "injection_busy"})
                        continue
                    if classifier is not None and injections.mode == "injectable":
                        try:
                            start_injection(seq)
                        except Exception:
                            LOG.exception("injection capture failed")
                            cancel_injection()
                            send({"type": "error", "v": PROTOCOL_VERSION,
                                  "seq": seq, "code": "capture_failed"})
                        continue
                    if classifier is None:
                        send({"type": "error", "v": PROTOCOL_VERSION,
                              "seq": seq, "code": "not_ready"})
                        continue
                    started = time.monotonic()
                    try:
                        frame = prepare_lit_capture()
                        result = classify_frame(classifier, frame, config)
                    except IlluminationFault as exc:
                        LOG.warning("Sorting blocked by illumination guard: %s", exc)
                        report_state(True, f"illumination_fault: {exc}")
                        send({"type": "error", "v": PROTOCOL_VERSION, "seq": seq,
                              "code": "illumination_fault"})
                        continue
                    except Exception as exc:
                        LOG.exception("classification failed")
                        last_error = f"classifier_failure: {exc}"[:120]
                        teardown()
                        next_retry = time.monotonic() + STARTUP_RETRY_S
                        send({"type": "error", "v": PROTOCOL_VERSION, "seq": seq,
                              "code": "classifier_failure"})
                        continue
                    message = result_message(seq, result)
                    message["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)
                    message["boot_id"] = boot_id
                    message["class_map_id"] = mapping
                    wire = with_route(message, result.class_id)
                    send(wire)
                    remember_result(result, seq, frame=frame, started=started, wire=wire)
                else:
                    send({"type": "error", "v": PROTOCOL_VERSION,
                          "seq": seq, "code": "unsupported_command"})
        finally:
            writer.close()
            if history is not None:
                history.close()
            teardown()
            if control is not None:
                control.close()
            if state_file is not None:
                state_file.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", help="YAML configuration file")
    parser.add_argument("--profile", help="JSON or TOML sorting profile; overrides machine settings")
    parser.add_argument("--image", help="Replay image rather than configured camera")
    parser.add_argument("--once", action="store_true", help="Classify one image and exit")
    parser.add_argument("--follow-image", action="store_true", help="Linux PTY simulator: reload atomic image replacements")
    parser.add_argument("--port", help="Override UART device path")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    if args.once and not args.image:
        parser.error("--once requires --image")
    try:
        config = load_config(args.config)
        profile = None
        name = None
        if args.profile:
            config, profile, name = import_profile(load_document(args.profile), config)
        return run(config, args.image, args.once, args.port, profile, name, follow_image=args.follow_image)
    except (OSError, ValueError) as exc:
        LOG.error("startup/runtime failure: %s", exc)
        return 1


if __name__ == "__main__":
    sys.exit(main())

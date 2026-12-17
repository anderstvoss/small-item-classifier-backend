"""Operational streaming, local control, and editable profile regressions."""
from copy import deepcopy
import json
import os
from pathlib import Path
import threading
import time

import numpy as np
import pytest

from small_item_classifier.color_profile import default_profile
from small_item_classifier.config import load_config
from small_item_classifier.operational_control import (
    ControlServer, publish_state, request_control,
)
from small_item_classifier.operational_profile import (
    export_profile, import_profile, validate_hot_swap,
)
from small_item_classifier.runtime import publish_preview
from small_item_classifier.desktop_core import SourceSpec, open_source


def test_full_profile_roundtrip_and_in_memory_isolation():
    baseline = load_config()
    document = export_profile(baseline, name="Inspection test")
    imported, routing, name = import_profile(document, baseline)
    assert imported == baseline
    assert routing is None
    assert name == "Inspection test"
    imported["classifier"]["min_area"] = 33
    assert baseline["classifier"]["min_area"] != 33
    assert validate_hot_swap(baseline, imported)["classifier"]["min_area"] == 33


def test_legacy_color_profile_loads_and_preserves_routes():
    baseline = load_config()
    legacy = default_profile(baseline, (640, 480))
    cfg, routing, name = import_profile(legacy, baseline)
    assert cfg["classifier"]["backend"] == "localized_hsv"
    assert name == legacy["name"]
    assert routing["routes"] == legacy["routes"]
    assert validate_hot_swap(baseline, cfg, routing) == cfg
    envelope = export_profile(cfg, routing, name)
    restored, restored_routing, _ = import_profile(envelope, cfg)
    assert restored == cfg
    assert restored_routing == routing


@pytest.mark.parametrize("field", ["camera", "serial"])
def test_hot_swap_rejects_hardware_changes(field):
    base = load_config()
    altered = deepcopy(base)
    altered[field]["fps" if field == "camera" else "baud"] += 1
    with pytest.raises(ValueError, match="require a service restart"):
        validate_hot_swap(base, altered)


def test_hot_swap_fails_closed_on_invalid_classes_and_lighting():
    base = load_config()
    altered = deepcopy(base)
    altered["classifier"]["classes"][0]["id"] = 0
    with pytest.raises(ValueError):
        validate_hot_swap(base, altered)
    altered = deepcopy(base)
    altered["lighting"]["rgb"] = [999, 0, 0]
    with pytest.raises(ValueError):
        validate_hot_swap(base, altered)


def test_group_restricted_unix_socket_and_response(tmp_path):
    path = tmp_path / "control.sock"
    server = ControlServer(path)
    assert path.stat().st_mode & 0o777 == 0o660
    holder = {}

    def client():
        holder["answer"] = request_control({"type": "get_active"}, path, timeout=1)

    task = threading.Thread(target=client)
    task.start()
    until = time.monotonic() + 1
    while task.is_alive() and time.monotonic() < until:
        server.poll(lambda req: {"ok": True, "type": req["type"]})
        time.sleep(0.002)
    task.join(1)
    assert holder["answer"] == {"ok": True, "type": "get_active"}
    server.close()
    assert not path.exists()


def test_atomic_state_and_latest_frame_caching(tmp_path):
    state_path = tmp_path / "state.json"
    publish_state(state_path, {"ready": True, "last_result": {"class_id": 2}})
    assert json.loads(state_path.read_text())["ready"]
    assert state_path.stat().st_mode & 0o777 == 0o640
    image_path = tmp_path / "preview.jpg"
    source = open_source(SourceSpec("snapshot", str(image_path)))
    assert source.read_rgb() is None
    frame = np.zeros((48, 64, 3), dtype=np.uint8)
    frame[:, :, 0] = 255
    publish_preview(frame, image_path)
    first = source.read_rgb()
    assert first.shape == frame.shape
    assert source.read_rgb() is first  # JPEG decode happens only on update
    previous = source.frame_revision
    time.sleep(0.003)
    frame[:, :, 0] = 0
    frame[:, :, 1] = 255
    publish_preview(frame, image_path)
    changed = source.read_rgb()
    assert source.frame_revision != previous
    assert changed[:, :, 1].mean() > 240
    os.utime(image_path, (time.time() - 10, time.time() - 10))
    assert source.read_rgb() is None


def test_default_graphical_boot_stream_and_control_contract():
    root = Path(__file__).resolve().parents[1]
    unit = (root / "image/rootfs-overlay/etc/systemd/system/small-item-classifier.service").read_text()
    seat = (root / "image/display-manager/lightdm.conf").read_text()
    hook = (root / "image/hooks/customize90-classifier").read_text()
    assert "SIC_PREVIEW_FPS=30" in unit
    assert "SIC_CONTROL_SOCKET=" in unit
    assert "SIC_STATE_FILE=" in unit
    assert "autologin-user=classifier-ui" in seat
    assert hook.count("/opt/small-item-classifier/current/.venv/bin/small-item-operator --config") == 2
    assert "--snapshot /run/small-item-classifier/remote-preview.jpg" in hook


def test_invalid_control_response_does_not_crash_service(tmp_path):
    import socket
    server = ControlServer(tmp_path / "control.sock")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(server.path))
            client.sendall(b'{"type":"test"}\n')
            server.poll(lambda _: {"ok": True, "bad": float("nan")})
            assert json.loads(client.recv(4096))["ok"] is False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(str(server.path))
            client.sendall(b'{"type":"test"}\n')
            server.poll(lambda _: {"ok": True})
            assert json.loads(client.recv(4096))["ok"] is True
    finally:
        server.close()

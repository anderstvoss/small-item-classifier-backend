"""Tk window smoke test under Xvfb; no camera device or UART required."""
from copy import deepcopy
import json
import os
import time
import pytest

pytest.importorskip("PIL")
if not os.environ.get("DISPLAY"):
    pytest.skip("Tk smoke requires an X display", allow_module_level=True)

import tkinter as tk

import numpy as np

from small_item_classifier.config import load_config
from small_item_classifier.color_profile import config_from_profile, default_profile
from small_item_classifier.operational_profile import export_profile, validate_hot_swap
from small_item_classifier.runtime import publish_preview


@pytest.mark.parametrize("routed", [False, True])
def test_operator_gui_video_and_execution_panels(monkeypatch, tmp_path, routed):
    from small_item_classifier import operator_gui

    baseline = load_config()
    baseline["camera"].update(width=120, height=80)
    baseline["roi"] = None
    baseline["classifier"]["ordered_priority"] = True
    routing = default_profile(baseline, (120, 80)) if routed else None
    if routing is not None:
        baseline = config_from_profile(routing, baseline)
    active = export_profile(baseline, routing, name="Bench profile")
    applied = []
    state = {"boot_id": "mock", "ready": True, "timestamp": time.time(), "result_number": 0,
             "injection": {"mode": "automated", "queue": [], "queue_policy": "fifo",
                           "pending": None, "annotation_enabled": False}}
    snapshot = tmp_path / "preview.jpg"
    status = tmp_path / "state.json"
    rgb = np.full((80, 120, 3), 160, dtype=np.uint8)
    publish_preview(rgb, snapshot)
    status.write_text(json.dumps(state), encoding="utf-8")

    calls = []

    def fake_control(action, *unused, **kwargs):
        calls.append(action)
        if action["type"] == "get_active":
            return {"ok": True, "profile": active, "injection": state["injection"]}
        if action["type"] == "set_mode":
            state["injection"]["mode"] = action["mode"]
            state["timestamp"] = time.time()
            status.write_text(json.dumps(state))
            return {"ok": True, "injection": state["injection"]}
        if action["type"] == "set_lighting":
            return {"ok": True, "lighting": action["lighting"]}
        if action["type"] == "apply_profile":
            document = action["profile"]
            applied.append(validate_hot_swap(baseline, document["config"],
                                             document["color_sort"]))
            active.clear()
            active.update(deepcopy(document))
        return {"ok": True, "injection": state["injection"]}

    monkeypatch.setattr(operator_gui, "request_control", fake_control)
    root = tk.Tk()
    try:
        app = operator_gui.OperatorApp(root, snapshot=str(snapshot),
                                       state=str(status), control=str(tmp_path / "socket"))
        root.update()
        assert app.current is not None
        assert app.current.shape == (80, 120, 3)
        assert app.auto_panel.winfo_manager() == "pack"
        # Draw a real inference rectangle in image coordinates, then apply it.
        app.drawing = (20, 10)
        monkeypatch.setattr(app, "_canvas_point", lambda event: (100, 70))
        app._drag_finish(None)
        box = [20, 10, 80, 60]
        if routed:
            assert app.config["roi"] is None
            assert app.config["classifier"]["region"]["bounds"] == box
            assert app.profile.draft["color_sort"]["region"]["bounds"] == box
            assert app.profile.draft["color_sort"]["routes"] == routing["routes"]
        else:
            assert app.config["roi"] == box
            assert app.config["classifier"]["region"] is None
        assert app.profile_activation.get() == "NOT APPLIED"
        app.apply_profile()
        assert applied and applied[-1] == app.config
        assert app.profile_activation.get() == "APPLIED"
        assert calls[-1]["type"] == "get_active"
        assert app.config["classifier"]["ordered_priority"]
        app.mode.set("developer")
        app._set_mode()
        root.update()
        assert app.auto_panel.winfo_manager() == "pack"
        assert app.developer_box.winfo_manager() == "pack"
        assert not app.inject_panel.winfo_manager()
        # The legacy selection uses the same persisted backend, not an alias
        # that the service would reject. Rule editing must not force priority.
        app.method.set("localized_hsv_legacy")
        app._method_changed()
        assert app.config["classifier"]["backend"] == "localized_hsv"
        assert not app.config["classifier"]["ordered_priority"]
        assert app.detector_button.winfo_manager() == "pack"
        app.rules.selection_clear(0, "end")
        app.rules.selection_set(0)
        app._select_rule()
        app.update_rule()
        assert not app.config["classifier"]["ordered_priority"]
        app.apply_profile()
        assert not applied[-1]["classifier"]["ordered_priority"]
        app._populate()
        assert app.method.get() == "localized_hsv_legacy"
        # Overlay only if the exact displayed JPEG belongs to this result.
        state["developer_result"] = {
            "timestamp": time.time(), "class_id": 1, "label": "red",
            "score": 1.0, "latency_ms": 2.0, "protocol": "byte", "output": "1",
            "preview_revision": snapshot.stat().st_mtime_ns,
            "details": {"bbox": [30, 20, 10, 10]},
        }
        app.latest_state = state
        app._render()
        assert any(app.canvas.type(item) == "text" and
                   app.canvas.itemcget(item, "text") == "DETECTED OBJECT"
                   for item in app.canvas.find_all())
        state["developer_result"]["preview_revision"] -= 1
        app._render()
        assert not any(app.canvas.type(item) == "text" and
                       app.canvas.itemcget(item, "text") == "DETECTED OBJECT"
                       for item in app.canvas.find_all())
        app.method.set("auto_object_hsv")
        app._method_changed()
        app.config["roi"] = box
        assert app.config["classifier"]["backend"] == "auto_object_hsv"
        assert app.config["classifier"]["ordered_priority"]
        assert not app.detector_button.winfo_manager()
        app.apply_profile()
        assert applied[-1]["classifier"]["backend"] == "auto_object_hsv"
        app.mode.set("injectable")
        app._set_mode()
        assert not app.developer_box.winfo_manager()
        root.update()
        assert app.inject_panel.winfo_manager() == "pack"
        assert app.queue_box.winfo_manager() == "pack"
        assert not app.prompt.winfo_manager()
        app.preload.set("12")
        app.preload_entry.focus_force()
        root.update()
        app.preload_entry.event_generate("<Return>")
        root.update()
        assert app.preload.get() == "12"
        assert app.preload_entry.selection_present()
        app.preload_entry.event_generate("<Return>")
        root.update()
        assert [a["classes"] for a in calls if a["type"] == "enqueue_classes"] == [[1, 2], [1, 2]]
        app.pending_id = "pending-request"
        state["injection"]["pending"] = {"id": "pending-request"}
        status.write_text(json.dumps(state))
        app._display_mode()
        root.update()
        assert app.prompt.winfo_manager() == "pack"
        app.mode.set("automated")
        app._set_mode()
        root.update()
        assert app.auto_panel.winfo_manager() == "pack"
    finally:
        root.destroy()


def test_led_slider_is_nonblocking_coalesces_and_preserves_profile(monkeypatch, tmp_path):
    from small_item_classifier import operator_gui
    import threading
    import time

    active = export_profile(load_config())
    active["config"]["lighting"]["settle_ms"] = 250
    calls = []
    pending = threading.Event()
    first_started = threading.Event()

    def fake_control(action, *unused, **kwargs):
        if action["type"] == "get_active":
            return {"ok": True, "profile": active, "injection": {}}
        if action["type"] == "set_lighting":
            calls.append(action)
            first_started.set()
            pending.wait(timeout=2)
            return {"ok": True, "lighting": action["lighting"],
                    "led": {"enabled": action["lighting"]["enabled"],
                            "rgb": action["lighting"]["rgb"],
                            "driver_open": True, "spi_acknowledged": True,
                            "estimated_max_current_ma": 20}}
        return {"ok": True}

    monkeypatch.setattr(operator_gui, "request_control", fake_control)
    root = tk.Tk()
    try:
        app = operator_gui.OperatorApp(root, snapshot=str(tmp_path/"missing.jpg"),
                                       state=str(tmp_path/"missing.json"))
        app.led_enabled.set(True)
        app.hue.set(0)
        app.saturation.set(100)
        app.value.set(100)
        app.brightness.set(20)
        before = time.monotonic()
        app._set_led()
        root.update()  # Must not wait for the service's first response.
        assert time.monotonic()-before < 0.15
        assert first_started.wait(1)
        app.hue.set(120)
        app._set_led()
        app.hue.set(240)
        app._set_led()
        assert app._led_busy()
        pending.set()
        until = time.monotonic()+2
        while app._led_busy() and time.monotonic() < until:
            root.update()
            time.sleep(0.005)
        root.update()
        assert len(calls) == 2, "intermediate slider commands must be coalesced"
        assert calls[-1]["lighting"]["rgb"] == [0, 0, 51]
        assert calls[-1]["lighting"]["settle_ms"] == 250
        assert app.config["lighting"]["rgb"] == [0, 0, 51]
        assert app.config["lighting"]["editor"]["brightness_pct"] == 20
        app.resend_led()
        until = time.monotonic()+2
        while app._led_busy() and time.monotonic() < until:
            root.update()
            time.sleep(0.005)
        root.update()
        assert calls[-1]["force"] is True
    finally:
        pending.set()
        root.destroy()


def test_production_views_show_applied_profile_and_history(monkeypatch, tmp_path):
    import time
    from small_item_classifier import operator_gui
    active = export_profile(load_config(), name="Active test profile")
    snapshot = tmp_path / "preview.jpg"
    status = tmp_path / "state.json"
    rgb = np.full((80, 120, 3), 160, dtype=np.uint8)
    publish_preview(rgb, snapshot)
    history = tmp_path / "sort-history"
    history.mkdir()
    publish_preview(rgb, history / "sort-test-1.jpg")
    state = {"boot_id": "test", "ready": True, "timestamp": time.time(),
             "profile_name": "Active test profile", "active_crop": [10, 10, 60, 40],
             "result_number": 1, "injection": {"mode": "automated", "queue": []},
             "sort_history": [{"number": 1, "timestamp": time.time(), "class_id": 1,
                               "label": "Red", "source": "inference", "inference_ms": 4.5,
                               "response_ms": 30.0, "image": "sort-test-1.jpg",
                               "image_status": "ready", "profile_name": "Active test profile",
                               "decision_kind": "hue", "decision_backend": "auto_object_hsv",
                               "decision_frame_size": [120, 80], "decision_crop": [20, 10, 60, 40],
                               "decision_object": [30, 20, 10, 10], "decision_mean_hue": 0.0,
                               "decision_hue_center": 0, "decision_hue_tolerance": 14}]}
    status.write_text(json.dumps(state))
    calls = []

    def fake_control(action, *unused, **kwargs):
        calls.append(action)
        return {"ok": True, "profile": active, "injection": state["injection"]}

    monkeypatch.setattr(operator_gui, "request_control", fake_control)
    root = tk.Tk()
    try:
        app = operator_gui.OperatorApp(root, snapshot=str(snapshot), state=str(status))
        root.update()
        app.enter_production()
        root.update()
        prod = app.production
        prod.update_state(state, rgb, 1)
        root.update()
        assert app.production_active and not app.work.winfo_manager()
        assert prod.profile.get() == "Applied: Active test profile"
        assert len(prod.table.get_children()) == 1
        assert "4.5 ms" in prod.table.item(prod.table.get_children()[0], "values")
        assert prod.canvas.find_all()
        prod.layout.set("Gallery")
        prod._switch()
        root.update()
        assert len(prod.tiles.winfo_children()) == 1
        assert ("sort-test-1.jpg", "Full frame") in prod.photos
        assert prod.gallery_controls.winfo_manager() == "pack"
        prod.gallery_view.set("Cropped")
        prod._refresh_rows()
        root.update()
        photo = prod.photos[("sort-test-1.jpg", "Cropped")]
        assert (photo.width(), photo.height()) == (60, 40)
        app.exit_production()
        assert app.work.winfo_manager() == "pack"
        assert [a["type"] for a in calls] == ["get_active"]
    finally:
        root.destroy()


@pytest.mark.parametrize("outcome", ["success", "reject", "stale", "disconnect"])
def test_apply_profile_verifies_readback_and_keeps_edits(monkeypatch, tmp_path, outcome):
    from small_item_classifier import operator_gui

    active = export_profile(load_config(), name="Active test")
    state = tmp_path / "state.json"
    state.write_text(json.dumps({"boot_id": "mock", "ready": True,
                                 "timestamp": time.time(), "injection": {}}))
    errors, calls = [], []
    def control(action, *args, **kwargs):
        calls.append(action["type"])
        if action["type"] == "get_active":
            if outcome == "disconnect" and "apply_profile" in calls:
                raise OSError("socket unavailable")
            return {"ok": True, "profile": deepcopy(active)}
        if action["type"] == "apply_profile":
            if outcome == "reject":
                return {"ok": False, "error": "candidate rejected"}
            if outcome == "success":
                active.clear()
                active.update(deepcopy(action["profile"]))
            return {"ok": True}
        return {"ok": True}

    monkeypatch.setattr(operator_gui, "request_control", control)
    monkeypatch.setattr(operator_gui.messagebox, "showerror",
                        lambda title, message, **kwargs: errors.append(message))
    root = tk.Tk()
    try:
        app = operator_gui.OperatorApp(root, state=str(state), snapshot=str(tmp_path / "missing.jpg"))
        assert app.profile_activation.get() == "APPLIED"
        original = app.config["classifier"]["classes"][0]["hue"]
        app.rule_hue.set(str((float(original) + 5) % 180))
        app.rule_saturation.set("65")
        app.rule_value.set("190")
        assert app.profile_activation.get() == "NOT APPLIED"
        app.apply_profile()  # Commits the edited field without another button.
        assert app.config["classifier"]["classes"][0]["hue"] != original
        assert app.config["classifier"]["classes"][0]["min_saturation"] == 65
        assert app.config["classifier"]["classes"][0]["min_value"] == 190
        assert "apply_profile" in calls
        if outcome == "success":
            assert app.profile_activation.get() == "APPLIED"
            assert active["config"] == app.config
            assert not errors
        else:
            assert app.profile_activation.get() == (
                "ACTIVE PROFILE UNVERIFIED" if outcome == "disconnect" else "NOT APPLIED")
            assert errors
            assert active["config"]["classifier"]["classes"][0]["hue"] == original
    finally:
        root.destroy()


def test_rule_switch_preserves_edits_and_tracks_runtime_digest(monkeypatch, tmp_path):
    from small_item_classifier import operator_gui

    active = export_profile(load_config(), name="Four-bin test")
    active["config"]["classifier"]["classes"] = active["config"]["classifier"]["classes"][:4]
    status = tmp_path / "state.json"
    state = {"boot_id": "test", "ready": True, "timestamp": time.time(),
             "injection": {}, "active_profile_digest": operator_gui.OperatorApp._signature(active)}
    status.write_text(json.dumps(state))
    monkeypatch.setattr(operator_gui, "request_control",
                        lambda *args, **kwargs: {"ok": True, "profile": deepcopy(active)})
    root = tk.Tk()
    try:
        app = operator_gui.OperatorApp(root, state=str(status), snapshot=str(tmp_path / "missing.jpg"))
        assert app.profile_activation.get() == "APPLIED"
        old_second = app.config["classifier"]["classes"][1]["hue"]
        app.rule_hue.set("8")
        app.rule_saturation.set("65")
        app.rule_value.set("190")
        app.rules.selection_clear(0, "end")
        app.rules.selection_set(1)
        app._select_rule()
        assert app.config["classifier"]["classes"][0]["hue"] == 8
        assert float(app.rule_hue.get()) == old_second
        assert app.config["classifier"]["classes"][0]["min_saturation"] == 65
        assert app.config["classifier"]["classes"][0]["min_value"] == 190
        app.rules.selection_clear(0, "end")
        app.rules.selection_set(0)
        app._select_rule()
        assert app.rule_saturation.get() == "65"
        assert app.rule_value.get() == "190"
        app.rule_value.set("256")
        assert not app.update_rule()
        assert app.config["classifier"]["classes"][0]["min_value"] == 190
        app.rule_saturation.set("")
        app.rule_value.set("")
        assert app.update_rule()
        assert "min_saturation" not in app.config["classifier"]["classes"][0]
        assert "min_value" not in app.config["classifier"]["classes"][0]
        app.rules.selection_clear(0, "end")
        app.rules.selection_set(1)
        app._select_rule()
        app.rule_hue.set("invalid")
        app.rules.selection_clear(0, "end")
        app.rules.selection_set(2)
        app._select_rule()
        assert app.rules.curselection() == (1,)
        assert app.rule_hue.get() == "invalid"
        app.rule_hue.set(str(old_second))
        assert app.profile_activation.get() == "NOT APPLIED"
        state["active_profile_digest"] = app._signature(app.profile.draft)
        status.write_text(json.dumps(state))
        app._poll()
        assert app.profile_activation.get() == "APPLIED"
        state["active_profile_digest"] = "different"
        status.write_text(json.dumps(state))
        app._poll()
        assert app.profile_activation.get() == "NOT APPLIED"
        state["timestamp"] = time.time() - 10
        status.write_text(json.dumps(state))
        app._poll()
        assert app.profile_activation.get() == "ACTIVE PROFILE UNVERIFIED"
    finally:
        root.destroy()

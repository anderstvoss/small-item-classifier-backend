"""Portable simulator and ADB orchestration tests; no USB device required."""
import json
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from small_item_classifier.android_simulator import ADB, Appliance, Simulator, local_call, parse_devices


def test_parse_devices():
    rows = parse_devices("List of devices attached\nABC device usb:1-1 model:Pixel_6\nXYZ unauthorized\nemulator-5554 device product:sdk\n")
    assert [r["serial"] for r in rows] == ["ABC", "XYZ", "emulator-5554"]
    assert rows[0]["model"] == "Pixel_6" and rows[1]["state"] == "unauthorized"


def test_adb_deployment_and_conflicting_reverse(tmp_path, monkeypatch):
    adb = ADB("fake-adb")
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"apk")
    commands = []
    mapping = []
    def run(*args, **kwargs):
        commands.append(args)
        if args == ("devices", "-l"):
            return "List of devices attached\nPHONE device usb:1-1 model:Pixel"
        assert args[:2] == ("-s", "PHONE")
        if args[2:4] == ("shell", "pm"):
            return "package:/data/app/base.apk"
        if args[2:4] == ("reverse", "--list"):
            return "\n".join(mapping)
        if args[2:4] == ("reverse", "--no-rebind"):
            mapping.append("usb tcp:8765 tcp:8765")
        return "Success"
    monkeypatch.setattr(adb, "run", run)
    assert "APK launched" in adb.connect("PHONE", apk)
    assert any(c[2:4] == ("install", "-r") for c in commands)
    assert any(c[2:4] == ("shell", "am") for c in commands)
    mapping[:] = ["usb tcp:8765 tcp:9999"]
    with pytest.raises(ValueError, match="another mapping"):
        adb.connect("PHONE")
    with pytest.raises(ValueError, match="authorized"):
        adb.connect("MISSING")


def test_real_gateway_simulator_contract(tmp_path):
    sim = Simulator(tmp_path, "a"*32, auto=False)
    app = Appliance(sim, port=0)
    def call(path, body=None):
        return local_call(app.port, sim.token, path, body)
    try:
        url = f"http://127.0.0.1:{app.port}/v1/capabilities"
        with urlopen(Request(url, headers={"X-SIC-USB": "1"}), timeout=3) as response:
            capabilities = json.load(response)
        assert capabilities["simulated"] and capabilities["usb_no_token"]
        request = Request(f"http://127.0.0.1:{app.port}/v1/dev/simulator",
                          data=b'{"action":"sort"}',
                          headers={"X-SIC-USB": "1", "Content-Type": "application/json"})
        with urlopen(request, timeout=3) as response:
            assert json.load(response)["ok"]
        assert call("/v1/state")["simulated"]
        assert call("/v1/dev/health")["hardware_connected"] is False
        state = call("/v1/state")
        assert state["last_result"]["class_id"] == 1
        assert state["sort_history"][0]["simulated"]
        assert call("/v1/control", {"type": "set_mode", "mode": "injectable"})["ok"]
        assert call("/v1/dev/simulator", {"action": "sort"})["ok"]
        pending = call("/v1/state")["injection"]["pending"]
        assert pending
        assert call("/v1/control", {"type": "submit_class", "request_id": pending["id"], "class_id": 3})["ok"]
        state = call("/v1/state")
        assert state["last_result"]["class_id"] == 3
        active = call("/v1/dev/active")["profile"]
        assert call("/v1/dev/validate-profile", {"profile": active})["ok"]
        assert call("/v1/dev/save-profile", {"name": "draft.json", "profile": active})["ok"]
        assert call("/v1/dev/profiles")["entries"][0]["name"] == "draft.json"
        assert call("/v1/dev/simulator", {"action": "fault", "fault": "camera disconnected"})["ok"]
        with pytest.raises(HTTPError) as error:
            call("/v1/state")
        assert error.value.code == 503
        assert call("/v1/dev/health")["runtime"]["ready"] is False
        assert call("/v1/dev/simulator", {"action": "fault", "fault": ""})["ok"]
        assert call("/v1/state")["ready"]
        assert call("/v1/control", {"type": "capture_image",
                                    "directory": str(sim.datasets / "manual")})["ok"]
        assert list((sim.datasets / "manual").glob("*.png"))
        with pytest.raises(HTTPError) as error:
            local_call(app.port, "bad", "/v1/state")
        assert error.value.code == 403
    finally:
        app.close()


def test_auto_history(tmp_path):
    sim = Simulator(tmp_path, "a"*32)
    app = Appliance(sim, port=0)
    try:
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            state = local_call(app.port, sim.token, "/v1/state")
            if state["sort_history"] and state["sort_history"][0]["image_status"] == "ready":
                break
            time.sleep(0.1)
        assert state["sort_history"][0]["image_status"] == "ready"
    finally:
        app.close()


def test_signing_mismatch_never_uninstalls_automatically(tmp_path, monkeypatch):
    adb = ADB("fake-adb")
    apk = tmp_path / "app.apk"
    apk.write_bytes(b"apk")
    commands = []

    def run(*args, **kwargs):
        commands.append(args)
        if args == ("devices", "-l"):
            return "List of devices attached\nPHONE device usb:1-1 model:Pixel"
        raise RuntimeError("INSTALL_FAILED_UPDATE_INCOMPATIBLE")

    monkeypatch.setattr(adb, "run", run)
    with pytest.raises(RuntimeError, match="adb -s PHONE uninstall org.smallitem.operator"):
        adb.connect("PHONE", apk)
    assert not any("uninstall" in command for command in commands)

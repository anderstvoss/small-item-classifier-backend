"""Native installer contract and native CSI capture without hardware."""
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest

from small_item_classifier.desktop_core import SourceSpec, open_source

REPO = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(sys.platform != "linux", reason="Linux shell installer")
def test_native_plan_and_flags():
    script = REPO / "scripts/install-pi.sh"
    subprocess.run(["bash", "-n", str(script)], check=True)
    result = subprocess.run(["bash", str(script), "--plan", "--rdp-user", "anton",
                             "--appliance"], check=True, text=True, capture_output=True)
    assert "TCP 3389" in result.stdout
    assert "inactive systemd units" in result.stdout
    assert "Preserve existing network" in result.stdout
    default = subprocess.run(["bash", str(script), "--plan"], check=True,
                             text=True, capture_output=True)
    assert "TCP 3389" not in default.stdout
    assert "inactive systemd units" not in default.stdout
    for bad in (["--rdp-user"], ["--rdp-user", "--appliance"], ["--unknown"]):
        assert subprocess.run(["bash", str(script), "--plan", *bad],
                              capture_output=True).returncode != 0


def test_pi_camera_source_uses_runtime_adapter(monkeypatch):
    from small_item_classifier import camera

    calls = []
    frame = np.zeros((4, 6, 3), dtype=np.uint8)

    class FakeCamera:
        def __init__(self, **options):
            calls.append(options)

        def capture(self):
            return frame

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(camera, "PiCamera", FakeCamera)
    options = {"width": 6, "height": 4, "fps": 10}
    source = open_source(SourceSpec("picamera"), options)
    assert source.read_rgb() is frame
    source.close()
    assert calls == [options, "closed"]


def test_pi_camera_cli_excludes_other_sources():
    from small_item_classifier.desktop import main

    with pytest.raises(SystemExit) as exc:
        main(["--pi-camera", "--camera", "0"])
    assert exc.value.code == 2

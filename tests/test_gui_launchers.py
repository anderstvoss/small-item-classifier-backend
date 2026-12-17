"""Test non-destructive Pi home launcher installation without Pi hardware."""
from pathlib import Path
import subprocess
import sys

import pytest

INSTALLER = Path(__file__).resolve().parents[1] / "image/rootfs-overlay/usr/local/libexec/sic-install-gui-launchers"


@pytest.mark.skipif(sys.platform != "linux", reason="Pi Linux shell launchers")
def test_install_launchers_preserves_existing_files(tmp_path):
    live = tmp_path / "start-classifier-gui.sh"
    live.write_text("user customization\n")
    monitor = tmp_path / "start-classifier-monitor.sh"
    monitor.symlink_to(tmp_path / "missing")
    subprocess.run(["bash", str(INSTALLER), str(tmp_path)], check=True)
    assert live.read_text() == "user customization\n"
    assert monitor.is_symlink()
    light = tmp_path / "start-classifier-lighting.sh"
    assert "small-item-operator" in light.read_text()
    assert light.stat().st_mode & 0o111
    subprocess.run(["sh", "-n", str(light)], check=True)
    subprocess.run(["bash", str(INSTALLER), str(tmp_path)], check=True)


@pytest.mark.skipif(sys.platform != "linux", reason="Pi Linux shell launchers")
def test_fresh_launchers(tmp_path):
    subprocess.run(["bash", str(INSTALLER), str(tmp_path)], check=True)
    for file in tmp_path.glob("*.sh"):
        assert file.stat().st_mode & 0o111
        subprocess.run(["sh", "-n", str(file)], check=True)
        assert "/opt/small-item-classifier/current/.venv/bin/small-item-operator" in file.read_text()
        assert "small-item-desktop" not in file.read_text()
        assert ".legacy-gui" not in file.read_text()
    assert len(list(tmp_path.glob("*.sh"))) == 3
    assert "--snapshot" in (tmp_path / "start-classifier-gui.sh").read_text()
    assert "--configured-camera" not in (tmp_path / "start-classifier-gui.sh").read_text()
    assert "--snapshot" in (tmp_path / "start-classifier-monitor.sh").read_text()

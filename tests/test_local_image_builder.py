"""Static checks for the local-only Raspberry Pi image build entry points."""

import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHELL_SCRIPTS = [
    "image/build.sh",
    "image/build-local.sh",
    "image/verify.sh",
    "image/hooks/customize90-classifier",
    "scripts/bootstrap-inplace-updater.sh",
]


@pytest.mark.parametrize("relative_path", SHELL_SCRIPTS)
def test_shell_syntax(relative_path: str) -> None:
    script = ROOT / relative_path
    assert script.is_file()
    subprocess.run(["bash", "-n", str(script)], check=True)


def test_local_build_help_without_setup() -> None:
    result = subprocess.run(
        ["bash", str(ROOT / "image/build-local.sh"), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--setup" in result.stdout
    assert "--check" in result.stdout
    assert "--legacy-gui" not in result.stdout
    assert "Windows" in result.stdout


def test_versioned_image_integration() -> None:
    hook = (ROOT / "image/hooks/customize90-classifier").read_text()
    image = (ROOT / "image/build.sh").read_text()
    service = (ROOT / "image/rootfs-overlay/etc/systemd/system/small-item-classifier.service").read_text()
    assert "releases/image-seed" in hook
    assert "scripts/classifier_update.py" in image
    assert "/opt/small-item-classifier/current/.venv" in service
    assert "SIC_READY_FILE=" in service


def test_legacy_migration_is_non_destructive() -> None:
    script = (ROOT / "scripts/bootstrap-inplace-updater.sh").read_text()
    assert 'cp -a "$legacy_app/." "$seed/"' in script
    assert 'cp -a "$old_classifier"' in script
    assert 'cp -a "$old_boot"' in script
    assert "systemctl restart small-item-classifier.service" in script
    assert "rm -rf /opt/classifier" not in script


def test_operator_only_image_contract():
    for path in ("image/hooks/customize90-classifier", "image/verify.sh"):
        source = (ROOT / path).read_text()
        assert "small-item-operator" in source
        assert "small-item-desktop" not in source
    for path in ("image/build.sh", "image/build-local.sh"):
        assert "--legacy-gui" not in (ROOT / path).read_text()

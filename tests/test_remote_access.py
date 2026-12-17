"""Offline remote-access contract; no image, root or real network needed."""
import os
from pathlib import Path
import shutil
import subprocess

import numpy as np
import pytest

from small_item_classifier.runtime import publish_preview

ROOT = Path(__file__).resolve().parents[1]
STAGER = ROOT / "image/remote-access.py"


def stage(tmp_path, *args):
    return subprocess.run(
        ["python3", str(STAGER), str(tmp_path / "stage"), *args],
        capture_output=True, text=True,
    )


@pytest.mark.parametrize("args", [
    ["--ssh-auth", "none"],
    ["--enable-remote-access"],
    ["--enable-remote-access", "--ssh-auth", "none", "--ethernet-mode", "dhcp"],
    ["--enable-remote-access", "--ssh-auth", "none", "--ssh-user", "classifier"],
    ["--enable-remote-access", "--ssh-auth", "none", "--hostname", "-bad"],
    ["--enable-remote-access", "--ssh-auth", "password"],
    ["--enable-remote-access", "--ssh-auth", "none", "--ssh-public-key", "x"],
    ["--enable-remote-access", "--ssh-auth", "none", "--ethernet-interface", "lo"],
])
def test_reject_invalid_combinations(tmp_path, args):
    result = stage(tmp_path, *args)
    assert result.returncode == 2
    assert not (tmp_path / "stage").exists()


def test_no_password_stage(tmp_path):
    result = stage(tmp_path, "--enable-remote-access", "--ssh-auth", "none")
    assert result.returncode == 0, result.stderr
    prepared = tmp_path / "stage"
    assert (prepared / "credential").read_text() == "\n"
    assert (prepared / "user").read_text().strip() == "classifier-debug"
    assert (prepared / "desktop").read_text().strip() == "both"
    assert (prepared / "rdp-credential").read_text() == "\n"
    assert (prepared / "mode").read_text().strip() == "direct"
    if os.name == "posix":
        assert prepared.stat().st_mode & 0o777 == 0o700


@pytest.mark.skipif(not shutil.which("openssl"), reason="requires openssl")
def test_password_stage_does_not_store_plaintext(tmp_path):
    password = tmp_path / "secret"
    password.write_text("private-password-for-testing-123\n")
    result = stage(tmp_path, "--enable-remote-access", "--ssh-auth", "password",
                   "--ssh-password-file", str(password))
    assert result.returncode == 0, result.stderr
    prepared = tmp_path / "stage"
    assert (prepared / "credential").read_text().startswith("$6$")
    assert all(b"private-password-for-testing-123" not in p.read_bytes()
               for p in prepared.iterdir())
    assert "private-password-for-testing-123" not in result.stdout + result.stderr


@pytest.mark.skipif(not shutil.which("ssh-keygen"), reason="requires ssh-keygen")
def test_public_key_stage(tmp_path):
    key = tmp_path / "key"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(key)], check=True)
    result = stage(tmp_path, "--enable-remote-access", "--ssh-public-key", str(key) + ".pub",
                   "--ethernet-mode", "dhcp", "--remote-desktop", "off")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "stage/credential").read_text().strip() == key.with_suffix(".pub").read_text().strip()
    assert all(b"PRIVATE KEY" not in p.read_bytes() for p in (tmp_path / "stage").iterdir())


@pytest.mark.skipif(not shutil.which("openssl"), reason="requires openssl")
def test_separate_rdp_password(tmp_path):
    password = tmp_path / "rdp-secret"
    password.write_text("separate-rdp-test-password\n")
    result = stage(tmp_path, "--enable-remote-access", "--ssh-auth", "none",
                   "--rdp-password-file", str(password))
    assert result.returncode == 0, result.stderr
    prepared = tmp_path / "stage"
    assert (prepared / "credential").read_text() == "\n"
    assert (prepared / "rdp-credential").read_text().startswith("$6$")
    assert all(b"separate-rdp-test-password" not in p.read_bytes() for p in prepared.iterdir())


@pytest.mark.parametrize("desktop", ["both", "vnc", "rdp", "off"])
def test_remote_desktop_modes(tmp_path, desktop):
    result = stage(tmp_path, "--enable-remote-access", "--ssh-auth", "none",
                   "--remote-desktop", desktop)
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "stage/desktop").read_text().strip() == desktop


def test_preview_atomic_and_rgb(tmp_path):
    import cv2

    image = np.zeros((24, 32, 3), dtype=np.uint8)
    image[:, :, 0] = 255
    path = tmp_path / "remote-preview.jpg"
    publish_preview(image, path)
    loaded = cv2.imread(str(path))
    assert loaded.shape == image.shape
    assert loaded[:, :, 2].mean() > 240  # RGB red is BGR red after decode
    assert loaded[:, :, 0].mean() < 15
    assert list(tmp_path.iterdir()) == [path]
    if os.name == "posix":
        assert path.stat().st_mode & 0o777 == 0o640


@pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")
def test_shell_syntax():
    for path in (
        "image/build.sh", "image/build-local.sh", "image/verify.sh",
        "image/hooks/customize90-classifier", "image/install-remote-access.sh",
        "image/remote-desktop.sh", "image/remote-account.sh", "image/verify-network.sh",
    ):
        subprocess.run(["bash", "-n", str(ROOT / path)], check=True)

def test_snapshot_source_missing_fresh_stale_and_recovers(tmp_path):
    import time
    from small_item_classifier.desktop_core import SourceSpec, open_source

    path = tmp_path / "operational.jpg"
    source = open_source(SourceSpec("snapshot", str(path)))
    assert source.read_rgb() is None
    image = np.zeros((24, 32, 3), dtype=np.uint8)
    image[:, :, 0] = 255
    publish_preview(image, path)
    assert source.read_rgb()[:, :, 0].mean() > 240
    stale = time.time() - 10
    os.utime(path, (stale, stale))
    assert source.read_rgb() is None
    publish_preview(image, path)
    assert source.read_rgb() is not None
    path.unlink()
    assert source.read_rgb() is None
    source.close()


@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("displaylink", [False, True])
@pytest.mark.parametrize("exit_code", [0, 9])
@pytest.mark.parametrize("headless", [False, True])
def test_build_staging_cleanup(tmp_path, enabled, displaylink, exit_code, headless):
    image = tmp_path / "image"
    image.mkdir()
    for name in ("build.sh", "remote-access.py", "install-remote-access.sh",
                 "remote-account.sh", "remote-desktop.sh", "remote-preview.py", "install-displaylink.sh"):
        shutil.copyfile(ROOT / "image" / name, image / name)
    shutil.copytree(ROOT / "image/display-manager", image / "display-manager")
    for name in ("src", "configs", "tools", "scripts"):
        (tmp_path / name).mkdir()
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / "tools/render_hardware.py").touch()
    (tmp_path / "scripts/classifier_update.py").touch()
    marker = image / "rootfs-overlay/opt/classifier-app/remote-access"
    marker.mkdir(parents=True)
    (marker / "stale").touch()
    stale_dm = marker.parent / "display-manager"
    stale_dm.mkdir()
    (stale_dm / "stale").touch()
    builder = tmp_path / "builder"
    builder.mkdir()
    script = builder / "rpi-image-gen"
    script.write_text(
        '#!/usr/bin/env bash\nset -eu\n'
        'stage=image/rootfs-overlay/opt/classifier-app\n'
        'if [[ "$EXPECT_REMOTE" == 1 ]]; then\n'
        '  test "$(cat "$stage/remote-access/auth")" = none\n'
        '  test ! -e "$stage/remote-access/stale"\n'
        'else\n  test ! -e "$stage/remote-access"\nfi\n'
        'if [[ "$EXPECT_DISPLAY" == 1 ]]; then\n'
        '  test -x "$stage/install-displaylink.sh"\n'
        'else\n  test ! -e "$stage/install-displaylink.sh"\nfi\n'
        'if [[ "$EXPECT_GUI" == 1 ]]; then\n'
        '  test -f "$stage/display-manager/install.sh"\n'
        '  test ! -e "$stage/display-manager/stale"\n'
        'else\n  test ! -e "$stage/display-manager"\nfi\n'
        'touch "$PROBE"\nexit "$BUILDER_EXIT"\n'
    )
    script.chmod(0o755)
    probe = tmp_path / "builder-reached"
    env = dict(os.environ, RPI_IMAGE_GEN=str(builder), EXPECT_REMOTE=str(int(enabled)),
               EXPECT_DISPLAY=str(int(displaylink)), EXPECT_GUI=str(int(not headless)),
               BUILDER_EXIT=str(exit_code), PROBE=str(probe))
    cmd = ["bash", str(image / "build.sh")]
    if enabled:
        cmd += ["--enable-remote-access", "--ssh-auth", "none"]
    if displaylink:
        cmd += ["--displaylink"]
    if headless:
        cmd += ["--headless"]
    result = subprocess.run(cmd, env=env, capture_output=True, text=True)
    assert result.returncode == exit_code, result.stderr
    assert probe.exists()
    assert not marker.exists()
    assert not (marker.parent / "install-displaylink.sh").exists()
    assert not stale_dm.exists()


@pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")
@pytest.mark.parametrize("user,entry,shadow,group,expected", [
    ("pi", "pi:x:1000:1000:Pi:/home/pi:/bin/bash", "pi:!:1:0:99999:7:::", "pi", "reuse"),
    ("pi", "pi:x:1000:1000:Pi:/home/pi:/bin/bash", "pi:*:1:0:99999:7:::", "pi", "reuse"),
    ("pi", "pi:x:1000:1000:Pi:/home/pi:/bin/bash", "pi:active:1:0:99999:7:::", "pi", "reject"),
    ("pi", "pi:x:999:999:Pi:/home/pi:/bin/bash", "pi:!:1:0:99999:7:::", "pi", "reject"),
    ("other", "other:x:1000:1000::/home/other:/bin/bash", "other:!:1:0:99999:7:::", "other", "reject"),
    ("pi", "", "", "", "create"),
    ("classifier-debug", "", "", "", "create"),
])
def test_remote_account_selection(user, entry, shadow, group, expected):
    # Mock account database and useradd: never touch host users.
    script = """
set -eu
getent() {
    case "$1" in
        passwd) [[ -n "$ENTRY" ]] && printf '%s\\n' "$ENTRY" ;;
        shadow) [[ -n "$SHADOW" ]] && printf '%s\\n' "$SHADOW" ;;
    esac
}
id() { printf '%s\\n' "$GROUP_NAME"; }
useradd() { echo CREATED; }
source "$1"
ensure_remote_account "$2"
"""
    proc = subprocess.run(
        ["bash", "-c", script, "_", str(ROOT / "image/remote-account.sh"), user],
        env=dict(os.environ, ENTRY=entry, SHADOW=shadow, GROUP_NAME=group),
        capture_output=True, text=True,
    )
    if expected == "reject":
        assert proc.returncode != 0
        assert "CREATED" not in proc.stdout
    else:
        assert proc.returncode == 0, proc.stderr
        assert ("CREATED" in proc.stdout) == (expected == "create")


@pytest.mark.skipif(not shutil.which("bash"), reason="requires bash")
@pytest.mark.parametrize("mode", ["direct", "dhcp"])
@pytest.mark.parametrize("conflict", [False, True])
def test_network_profile_precedence(tmp_path, mode, conflict):
    network = tmp_path / "etc/systemd/network"
    network.mkdir(parents=True)
    marker = tmp_path / "etc/small-item-classifier/remote-access-enabled"
    marker.parent.mkdir(parents=True)
    marker.write_text(f"mode={mode}\ninterface=eth0\n")
    nm = tmp_path / "etc/NetworkManager/conf.d/90-sic-remote.conf"
    nm.parent.mkdir(parents=True)
    nm.write_text("[keyfile]\nunmanaged-devices=interface-name:eth0\n")
    # Reproduce the observed upstream default.
    (network / "01-eth0.network").write_text("[Match]\nName=eth0\n[Network]\nDHCP=yes\n")
    profile = "[Match]\nName=eth0\n\n[Link]\nRequiredForOnline=no\n\n[Network]\nIPv6AcceptRA=no\nLinkLocalAddressing=ipv4\n"
    if mode == "direct":
        profile += "DHCP=no\nAddress=10.77.0.2/30\nConfigureWithoutCarrier=yes\nIgnoreCarrierLoss=yes\n"
    else:
        profile += "DHCP=ipv4\n"
    (network / "00-sic-remote.network").write_text(profile)
    if conflict:
        vendor = tmp_path / "usr/lib/systemd/network"
        vendor.mkdir(parents=True)
        (vendor / "00-override.network").write_text("[Match]\nName=eth0\n[Network]\nDHCP=yes\n")
    result = subprocess.run(
        ["bash", str(ROOT / "image/verify-network.sh"), str(tmp_path)],
        capture_output=True, text=True,
    )
    assert (result.returncode == 0) == (not conflict), result.stderr
    if conflict:
        assert "Earlier networkd profile" in result.stderr

"""Lightweight build-wrapper regression checks; no image download or root required."""
import os
import shutil
import sys
import subprocess
from pathlib import Path

import pytest


pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux image build tooling")
REPO = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("arch", ["x86_64", "aarch64"])
@pytest.mark.parametrize("displaylink", [False, True])
@pytest.mark.parametrize("headless", [False, True])
def test_full_build_invocation(tmp_path, arch, displaylink, headless):
    repo = tmp_path / "repo"
    image = repo / "image"
    image.mkdir(parents=True)
    shutil.copy2(REPO / "image/build.sh", image / "build.sh")
    (repo / "tools").mkdir()
    (repo / "tools/render_hardware.py").write_text("pass\n")
    (repo / "scripts").mkdir()
    (repo / "scripts/classifier_update.py").write_text("# updater\n")
    (repo / "src").mkdir()
    (repo / "configs").mkdir()
    (repo / "pyproject.toml").write_text("")
    (image / "install-displaylink.sh").write_text("# driver\n")
    (image / "display-manager").mkdir()
    (image / "display-manager/install.sh").write_text("# display manager\n")
    (image / "config").mkdir()
    config = image / "config/classifier.yaml"
    config.write_text("")
    builder = tmp_path / "builder"
    builder.mkdir()
    executable = builder / "rpi-image-gen"
    executable.write_text(
        '#!/bin/bash\nset -eu\nprintf "%s\\n" "$@" > "$ARGS"\n'
        'umask > "$MASK"\n'
        'printf "%s\\n" \'CFG IGconf_device_user1passhash=$6$testsalt$testhash\'\n'
        'if test -f "$STAGE/install-displaylink.sh"; then echo yes > "$MARKER"; fi\n'
        'if test -f "$STAGE/display-manager/install.sh"; then echo yes > "$DM_MARKER"; fi\n'
    )
    executable.chmod(0o755)
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    uname = fake_bin / "uname"
    uname.write_text(f"#!/bin/sh\necho {arch}\n")
    uname.chmod(0o755)
    stage = image / "rootfs-overlay/opt/classifier-app"
    env = dict(os.environ, PATH=f"{fake_bin}:{os.environ['PATH']}",
               RPI_IMAGE_GEN=str(builder), ARGS=str(tmp_path / "args"),
               STAGE=str(stage), MARKER=str(tmp_path / "marker"),
               DM_MARKER=str(tmp_path / "dm-marker"), MASK=str(tmp_path / "mask"))
    args = ["bash", str(image / "build.sh"), str(config)]
    if displaylink:
        args.append("--displaylink")
    if headless:
        args.append("--headless")
    result = subprocess.run(["bash", "-c", 'umask 077; exec "$@"', "bash", *args],
                            env=env, check=True, text=True, capture_output=True)
    assert (tmp_path / "mask").read_text().strip() == "0022"
    assert "$6$testsalt$testhash" not in result.stdout
    assert "[REDACTED_PASSWORD_HASH]" in result.stdout
    assert (tmp_path / "args").read_text().splitlines() == [
        "build", "-S", str(image), "-c", str(config)
    ]
    assert (tmp_path / "marker").exists() == displaylink
    assert not (stage / "install-displaylink.sh").exists()
    assert (tmp_path / "dm-marker").exists() == (not headless)
    assert not (stage / "display-manager").exists()


def test_hook_executable_and_uart_dropin():
    assert os.access(REPO / "image/hooks/customize90-classifier", os.X_OK)
    fragment = REPO / "image/layer/sic-boot.d/for/linux-base/cmdline.d/90-sic-uart"
    assert fragment.read_text().split() == [
        "-console=serial0*", "-console=ttyAMA0*", "-console=ttyS0*"
    ]


@pytest.mark.parametrize("path", ["build.sh", "build-local.sh", "install-displaylink.sh",
                                     "verify.sh", "hooks/customize90-classifier",
                                     "display-manager/install.sh", "display-manager/setup.sh"])
def test_shell_syntax(path):
    subprocess.run(["bash", "-n", str(REPO / "image" / path)], check=True)

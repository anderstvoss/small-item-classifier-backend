"""Exercise feature-flag staging without rpi-image-gen, root, or networking."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest


REPO = Path(__file__).resolve().parents[1]


@pytest.mark.skipif(shutil.which("bash") is None, reason="requires bash")
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize("builder_exit", [0, 9])
def test_displaylink_staging(tmp_path, enabled, builder_exit):
    image = tmp_path / "image"
    image.mkdir()
    shutil.copyfile(REPO / "image" / "build.sh", image / "build.sh")
    shutil.copyfile(
        REPO / "image" / "install-displaylink.sh", image / "install-displaylink.sh"
    )
    shutil.copytree(REPO / "image" / "display-manager", image / "display-manager")
    (image / "hooks").mkdir()
    (image / "hooks" / "customize90-classifier").touch()
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "render_hardware.py").touch()
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "classifier_update.py").touch()
    for name in ("src", "configs"):
        (tmp_path / name).mkdir()
    (tmp_path / "pyproject.toml").touch()
    stage = image / "rootfs-overlay" / "opt" / "classifier-app"
    stage.mkdir(parents=True)
    marker = stage / "install-displaylink.sh"
    marker.write_text("stale")
    builder = tmp_path / "fake-builder"
    builder.mkdir()
    executable = builder / "rpi-image-gen"
    executable.write_text(
        "#!/usr/bin/env bash\n"
        "set -eu\n"
        'if [[ "$EXPECT_DISPLAYLINK" == 1 ]]; then\n'
        '  cmp image/install-displaylink.sh "$FLAG_PATH"\n'
        '  test -x "$FLAG_PATH"\n'
        'else\n'
        '  test ! -e "$FLAG_PATH"\n'
        'fi\n'
        'test -f image/rootfs-overlay/opt/classifier-app/display-manager/install.sh\n'
        'touch "$TEST_PROBE"\n'
        'exit "$BUILDER_EXIT"\n'
    )
    executable.chmod(0o755)
    probe = tmp_path / "builder-reached"
    env = dict(
        os.environ,
        RPI_IMAGE_GEN=str(builder),
        EXPECT_DISPLAYLINK=str(int(enabled)),
        FLAG_PATH=str(marker),
        TEST_PROBE=str(probe),
        BUILDER_EXIT=str(builder_exit),
    )
    command = ["bash", str(image / "build.sh"), str(image / "config.yaml")]
    if enabled:
        command.append("--displaylink")
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    assert result.returncode == builder_exit, result.stdout + result.stderr
    assert probe.exists()
    assert not marker.exists()
    assert not (stage / "display-manager").exists()


@pytest.mark.skipif(shutil.which("bash") is None, reason="requires bash")
def test_displaylink_shell_syntax():
    for path in (
        "image/build.sh",
        "image/build-local.sh",
        "image/install-displaylink.sh",
        "image/hooks/customize90-classifier",
        "image/verify.sh",
    ):
        subprocess.run(["bash", "-n", str(REPO / path)], check=True)
    result = subprocess.run(
        ["bash", str(REPO / "image" / "build-local.sh"), "--help"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "--displaylink" in result.stdout

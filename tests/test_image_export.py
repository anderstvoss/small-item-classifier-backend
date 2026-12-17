"""Export and offline SSH validation regressions; no image download."""
import gzip
import os
from pathlib import Path
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux tooling")
IMAGE = Path(__file__).resolve().parents[1] / "image"


def fake_bin(tmp_path, scripts):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, content in scripts.items():
        file = bin_dir / name
        file.write_text("#!/bin/bash\nset -eu\n" + content + "\n")
        file.chmod(0o755)
    return dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}")


def test_export_recovery(tmp_path):
    env = fake_bin(tmp_path, {"podman": 'shift; exec "$@"'})
    work = tmp_path / "work"
    deploy = work / "deploy-test"
    deploy.mkdir(parents=True)
    out = tmp_path / "out"
    raw = b"fake disk image" * 100
    compressed = gzip.compress(raw)
    source = deploy / "test.img.gz"
    source.write_bytes(compressed)
    args = ["bash", str(IMAGE / "export-local.sh"), str(work), str(out)]
    subprocess.run(args, env=env, check=True)
    assert (out / "test.img").read_bytes() == raw
    assert (out / "test.img.gz").read_bytes() == compressed
    # Recovery from an older compressed-only export.
    (out / "test.img").unlink()
    (out / "SHA256SUMS").write_text("old manifest\n")
    subprocess.run(args, env=env, check=True)
    subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=out, check=True)
    assert len((out / "SHA256SUMS").read_text().splitlines()) == 2
    subprocess.run(args, env=env, check=True)
    # Never clobber an unrelated output.
    (out / "test.img").write_bytes(b"other image")
    assert subprocess.run(args, env=env).returncode != 0
    assert (out / "test.img").read_bytes() == b"other image"
    (deploy / "other.img.gz").write_bytes(compressed)
    assert subprocess.run(args, env=env).returncode != 0


def test_corrupt_export_does_not_publish(tmp_path):
    env = fake_bin(tmp_path, {"podman": 'shift; exec "$@"'})
    deploy = tmp_path / "work/deploy-test"
    deploy.mkdir(parents=True)
    (deploy / "test.img.gz").write_bytes(b"invalid gzip")
    out = tmp_path / "out"
    args = ["bash", str(IMAGE / "export-local.sh"), str(deploy.parent), str(out)]
    assert subprocess.run(args, env=env).returncode != 0
    assert not list(out.iterdir())


@pytest.mark.parametrize("failure", ["none", "keygen", "sshd"])
def test_ssh_cleanup(tmp_path, failure):
    root = tmp_path / "root"
    (root / "etc/ssh").mkdir(parents=True)
    (root / "dev").mkdir()
    env = fake_bin(tmp_path, {
        "mount": 'test "$1" = --rbind; test "$2" = /dev; ln -s /dev/null "$3/null"',
        "chroot": """root="$1"; shift
if [[ "$1" == /usr/bin/ssh-keygen ]]; then
  touch "$root/etc/ssh/ssh_host_test_key" "$root/etc/ssh/ssh_host_test_key.pub"
  [[ "$FAILURE" != keygen ]]
else
  [[ "$FAILURE" != sshd ]]
fi""",
    })
    env["FAILURE"] = failure
    result = subprocess.run(["bash", str(IMAGE / "verify-ssh.sh"), str(root)], env=env)
    assert (result.returncode == 0) == (failure == "none")
    assert not list((root / "etc/ssh").glob("ssh_host_*"))
    assert (root / "dev/null").is_char_device()


@pytest.mark.parametrize("name", ["export-local.sh", "verify-ssh.sh"])
def test_shell_syntax(name):
    subprocess.run(["bash", "-n", str(IMAGE / name)], check=True)

"""Host-only checks for offline update bundles; no Pi hardware or network required."""
from __future__ import annotations

import io
import importlib.util
import json
from pathlib import Path
import sys
import tarfile
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import offline_install as offline  # noqa: E402
_spec = importlib.util.spec_from_file_location(
    "deploy_pi_ssh", Path(__file__).resolve().parents[1] / "scripts/deploy-pi-ssh.py"
)
assert _spec is not None and _spec.loader is not None
deploy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(deploy)


def make_source(*, malicious: bool = False, symlink: bool = False) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        for name, data in (
            ("pyproject.toml", b"[project]\nname='small-item-classifier'\n"),
            ("src/small_item_classifier/runtime.py", b"# sample\n"),
        ):
            if malicious and name == "pyproject.toml":
                name = "../escape"
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        if symlink:
            info = tarfile.TarInfo("escape-link")
            info.type = tarfile.SYMTYPE
            info.linkname = "/etc/passwd"
            tar.addfile(info)
    return stream.getvalue()


def make_wheel() -> bytes:
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w") as zf:
        zf.writestr("small_item_classifier-0.1.0.dist-info/WHEEL",
                    "Wheel-Version: 1.0\nGenerator: test\n"
                    "Root-Is-Purelib: true\nTag: py3-none-any\n")
    return stream.getvalue()


def bundle_file(tmp_path: Path, source: bytes | None = None,
                *, bad_checksum: bool = False, name: str = "classifier-bundle.tar.gz") -> Path:
    source = source if source is not None else make_source()
    wheel = make_wheel()
    wheel_name = "small_item_classifier-0.1.0-py3-none-any.whl"
    manifest = {
        "format": 1, "commit": "a" * 40,
        "source_sha256": "b" * 64 if bad_checksum else offline.digest(source),
        "wheel": wheel_name, "wheel_sha256": offline.digest(wheel),
    }
    path = tmp_path / name
    with tarfile.open(path, "w:gz") as archive:
        for filename, contents in (
            ("manifest.json", json.dumps(manifest).encode()),
            ("source.tar", source),
            (wheel_name, wheel),
        ):
            deploy.tar_add_bytes(archive, filename, contents)
    return path


def test_round_trip_and_safe_extraction(tmp_path: Path):
    bundle = bundle_file(tmp_path)
    manifest, source, wheel = offline.read_bundle(bundle)
    assert manifest["commit"] == "a" * 40
    assert wheel == make_wheel()
    dst = tmp_path / "release"
    dst.mkdir()
    offline.extract_source(source, dst)
    assert (dst / "src/small_item_classifier/runtime.py").read_bytes() == b"# sample\n"
    assert not (tmp_path / "escape").exists()


def test_bad_transport_hash_rejected(tmp_path: Path):
    with pytest.raises(offline.UpdateError, match="checksum"):
        offline.read_bundle(bundle_file(tmp_path, bad_checksum=True))


@pytest.mark.parametrize("source", [make_source(malicious=True), make_source(symlink=True)])
def test_unsafe_source_never_escapes_staging(tmp_path: Path, source: bytes):
    dst = tmp_path / "release"
    dst.mkdir()
    with pytest.raises(offline.UpdateError, match="unsafe|symlinks"):
        offline.extract_source(source, dst)
    assert not (tmp_path / "escape").exists()
    assert not (dst / "escape-link").exists()


def test_refuse_symlinked_bundle(tmp_path: Path):
    bundle = bundle_file(tmp_path)
    link = tmp_path / "link.tar.gz"
    link.symlink_to(bundle)
    with pytest.raises(offline.UpdateError, match="regular file"):
        offline.read_bundle(link)


def test_invalid_wheel_name_rejected(tmp_path: Path):
    wheel = make_wheel()
    source = make_source()
    manifest = {
        "format": 1, "commit": "a" * 40,
        "source_sha256": offline.digest(source),
        "wheel": "compiled-cp313-linux_aarch64.whl",
        "wheel_sha256": offline.digest(wheel),
    }
    bundle = tmp_path / "bad.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        for name, content in (
            ("manifest.json", json.dumps(manifest).encode()),
            ("source.tar", source),
            ("compiled-cp313-linux_aarch64.whl", wheel),
        ):
            deploy.tar_add_bytes(archive, name, content)
    with pytest.raises(offline.UpdateError, match="pure-Python"):
        offline.read_bundle(bundle)


def test_idle_ack_required_without_side_effects(monkeypatch, tmp_path: Path):
    monkeypatch.setattr(offline.os, "geteuid", lambda: 0)
    assert offline.main(["--bundle", str(tmp_path / "missing.tar.gz")]) == 1


def test_remote_directory_restricts_shell_injection():
    assert deploy.SSH_TEMP_RE.fullmatch("/tmp/sic-deploy.abc123")
    assert not deploy.SSH_TEMP_RE.fullmatch("/tmp/sic-deploy.abc123; echo BAD")
    assert not deploy.SSH_TEMP_RE.fullmatch("/var/tmp/sic-deploy.abc123")


def test_prepared_release_is_traversable_by_service_user(tmp_path: Path, monkeypatch):
    cfg = offline.load_config(str(tmp_path / "missing-config.json"))
    cfg["root"] = str(tmp_path / "opt")
    cfg["app_config"] = str(tmp_path / "config.yaml")
    (tmp_path / "config.yaml").write_text("classifier: {}\n", encoding="utf-8")
    updater = offline.Updater(cfg)

    def pretend_execute(args, *, git=False):
        # A hardware-independent fake for venv creation and package commands.
        if args[1:4] == ["-m", "venv", "--system-site-packages"]:
            bin_dir = Path(args[-1]) / "bin"
            bin_dir.mkdir(parents=True)
            (bin_dir / "python").write_text("#!fake\n", encoding="utf-8")
            (bin_dir / "small-item-classifier").write_text("#!fake\n", encoding="utf-8")
        return ""

    monkeypatch.setattr(updater, "execute", pretend_execute)
    source = make_source()
    wheel = make_wheel()
    manifest = {
        "commit": "a" * 40, "wheel": "small_item_classifier-0.1.0-py3-none-any.whl",
        "wheel_sha256": offline.digest(wheel),
    }
    sha = offline.prepare(updater, manifest, source, wheel)
    release = Path(cfg["root"]) / "releases" / sha
    assert release.stat().st_mode & 0o777 == 0o755
    assert (release / ".prepared.json").is_file()
    assert not (release / ".install-wheel").exists()


def test_build_host_wheel_from_committed_checkout(tmp_path: Path):
    """Integration smoke test: package HEAD without building an SD image or reaching PyPI."""
    if (importlib.util.find_spec("setuptools") is None or
            importlib.util.find_spec("wheel") is None):
        pytest.skip("host wheel build prerequisites not installed")
    root = Path(__file__).resolve().parents[1]
    sha, bundle = deploy.build_bundle(root, tmp_path, python=sys.executable)
    manifest, source, wheel = offline.read_bundle(bundle)
    assert manifest["commit"] == sha
    assert source and wheel
    assert (tmp_path / "offline_install.py").is_file()
    assert (tmp_path / "classifier_update.py").is_file()


def test_deploy_authenticates_once_and_reuses_ssh_master(monkeypatch, tmp_path: Path):
    """All remote operations use one password-authenticated SSH master."""
    calls = []
    remote_dir = "/tmp/sic-deploy.FHVnp8RG"

    def fake_run(command, *, cwd=None, capture=False):
        calls.append(command)
        if command[0] == "ssh" and "mktemp -d" in command[-1]:
            return remote_dir
        return ""

    def fake_bundle(root, output, *, python):
        return "a" * 40, output / "classifier-bundle.tar.gz"

    monkeypatch.setattr(deploy, "run", fake_run)
    monkeypatch.setattr(deploy, "build_bundle", fake_bundle)
    deploy.deploy(tmp_path, "pi@10.77.0.2", python=sys.executable, pull=False)

    masters = [c for c in calls if c[0] == "ssh" and "-M" in c]
    assert len(masters) == 1
    assert "-N" in masters[0] and "-f" in masters[0]
    assert "ControlMaster=yes" in masters[0]
    socket = masters[0][masters[0].index("-S") + 1]
    assert socket.endswith("/master.sock")

    # Three SCP transfers + mktemp + activation + cleanup, all multiplexed.
    transfers = [c for c in calls if c[0] == "scp"]
    assert len(transfers) == 3
    remote_ops = [c for c in calls if c[0] in ("ssh", "scp")
                  and "-O" not in c and "-M" not in c]
    assert len(remote_ops) == 6
    for command in remote_ops:
        assert "BatchMode=yes" in command
        assert f"ControlPath={socket}" in command
        assert "ControlMaster=auto" in command
    activation = next(c for c in remote_ops if "sudo /usr/bin/python3" in c[-1])
    assert f"sudo /usr/bin/python3 -B {remote_dir}/offline_install.py" in activation[-1]
    cleanup = next(c for c in remote_ops if "rmdir --" in c[-1])
    assert cleanup[-1].endswith(f"rmdir -- {remote_dir}")
    shutdown = calls[-1]
    assert shutdown == ["ssh", "-S", socket, "-O", "exit", "pi@10.77.0.2"]


def test_ssh_master_closes_and_remote_files_cleaned_on_failure(monkeypatch, tmp_path: Path):
    calls = []

    def fake_run(command, *, cwd=None, capture=False):
        calls.append(command)
        if command[0] == "ssh" and "mktemp -d" in command[-1]:
            return "/tmp/sic-deploy.TESTabc"
        if command[0] == "ssh" and "sudo /usr/bin/python3 -B" in command[-1]:
            raise RuntimeError("simulated activation failure")
        return ""

    def fake_bundle(root, output, *, python):
        return "a" * 40, output / "classifier-bundle.tar.gz"

    monkeypatch.setattr(deploy, "run", fake_run)
    monkeypatch.setattr(deploy, "build_bundle", fake_bundle)
    with pytest.raises(RuntimeError, match="simulated activation failure"):
        deploy.deploy(tmp_path, "pi@10.77.0.2", python=sys.executable, pull=False)

    assert any(c[0] == "ssh" and "rmdir --" in c[-1] for c in calls)
    assert calls[-1][0] == "ssh" and calls[-1][-2:] == ["exit", "pi@10.77.0.2"]

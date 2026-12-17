#!/usr/bin/env python3
"""Install a host-built application bundle on an offline Pi using existing release rollback.

This script and classifier_update.py are copied to a temporary directory over
SSH. Nothing is fetched from GitHub or PyPI on the Raspberry Pi.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from classifier_update import (
    DEFAULT_CONFIG, SHA_RE, UpdateError, Updater, atomic_json, load_config,
)

MAX_MEMBER = 100 * 1024 * 1024
WHEEL_RE = re.compile(r"^small_item_classifier-[A-Za-z0-9_.+]+-py3-none-any\.whl$")


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_bundle(bundle: Path) -> tuple[dict, bytes, bytes]:
    """Verify the complete transport bundle before modifying any release."""
    if not bundle.is_file() or bundle.is_symlink():
        raise UpdateError("bundle must be a regular file")
    with tarfile.open(bundle, "r:gz") as tar:
        members = tar.getmembers()
        if len(members) != 3 or any(not m.isfile() or m.size > MAX_MEMBER for m in members):
            raise UpdateError("bundle must contain three bounded regular files")
        files = {}
        for member in members:
            if member.name in files or "/" in member.name or member.name.startswith("."):
                raise UpdateError("unsafe or duplicate bundle member")
            source = tar.extractfile(member)
            if source is None:
                raise UpdateError("unreadable bundle member")
            files[member.name] = source.read(MAX_MEMBER + 1)
        if "manifest.json" not in files or "source.tar" not in files:
            raise UpdateError("incomplete bundle")
    try:
        manifest = json.loads(files["manifest.json"])
    except (ValueError, UnicodeDecodeError) as exc:
        raise UpdateError("invalid manifest") from exc
    if not isinstance(manifest, dict) or set(manifest) != {
        "format", "commit", "source_sha256", "wheel", "wheel_sha256"
    }:
        raise UpdateError("unexpected bundle manifest")
    sha = manifest["commit"]
    wheel_name = manifest["wheel"]
    if manifest["format"] != 1 or not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise UpdateError("invalid bundle commit or format")
    if not isinstance(wheel_name, str) or not WHEEL_RE.fullmatch(wheel_name):
        raise UpdateError("only a pure-Python classifier wheel is supported")
    if set(files) != {"manifest.json", "source.tar", wheel_name}:
        raise UpdateError("wheel not present in bundle")
    source = files["source.tar"]
    wheel = files[wheel_name]
    if (digest(source) != manifest["source_sha256"] or
            digest(wheel) != manifest["wheel_sha256"]):
        raise UpdateError("bundle checksum mismatch")
    with zipfile.ZipFile(io.BytesIO(wheel)) as zf:
        metadata = [p for p in zf.namelist() if p.endswith(".dist-info/WHEEL")]
        if len(metadata) != 1:
            raise UpdateError("wheel metadata missing")
        wheel_metadata = zf.read(metadata[0]).decode("utf-8")
        if "Tag: py3-none-any" not in wheel_metadata or "Root-Is-Purelib: true" not in wheel_metadata:
            raise UpdateError("cross-platform pure Python wheel required")
    return manifest, source, wheel


def extract_source(source: bytes, destination: Path) -> None:
    """Extract committed source with no links, device files or path traversal."""
    with tarfile.open(fileobj=io.BytesIO(source), mode="r:") as tar:
        for member in tar:
            path = PurePosixPath(member.name)
            if (path.is_absolute() or not path.parts or
                    any(part in ("..", ".") for part in path.parts) or
                    member.size > MAX_MEMBER):
                raise UpdateError("unsafe source path")
            target = destination.joinpath(*path.parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with tar.extractfile(member) as src, target.open("xb") as out:
                    shutil.copyfileobj(src, out)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)
            else:
                raise UpdateError("symlinks and special files are prohibited in source bundle")


def prepare(updater: Updater, manifest: dict, source: bytes, wheel: bytes) -> str:
    sha = manifest["commit"]
    release = updater.releases / sha
    marker = release / ".prepared.json"
    if marker.is_file():
        prepared = json.loads(marker.read_text(encoding="utf-8"))
        if (prepared.get("commit") == sha and
                (release / ".venv/bin/small-item-classifier").is_file()):
            return sha
    if release.exists() or release.is_symlink():
        if updater.release_id(updater.current) == sha:
            raise UpdateError("active release incomplete; cannot replace")
        if release.is_symlink() or not release.is_dir():
            raise UpdateError("unexpected release path")
        shutil.rmtree(release)
    updater.releases.mkdir(parents=True, exist_ok=True)
    temporary = Path(tempfile.mkdtemp(prefix=".ssh-stage-", dir=updater.releases))
    try:
        extract_source(source, temporary)
        if not (temporary / "pyproject.toml").is_file() or not (
            temporary / "src/small_item_classifier/runtime.py"
        ).is_file():
            raise UpdateError("bundle does not contain the classifier application")
        temporary.chmod(0o755)  # service runs as non-root classifier
        temporary.rename(release)
    finally:
        if temporary.exists():
            shutil.rmtree(temporary)
    try:
        wheels = release / ".install-wheel"
        wheels.mkdir()
        wheel_file = wheels / manifest["wheel"]
        wheel_file.write_bytes(wheel)
        py = str(release / ".venv/bin/python")
        updater.execute([updater.cfg["python"], "-m", "venv", "--system-site-packages",
                         str(release / ".venv")])
        # Never resolve requirements on the Pi. Existing APT/Python runtime
        # dependencies must already be present; validate imports below.
        updater.execute([py, "-m", "pip", "install", "--no-index", "--no-deps",
                         "--no-build-isolation", str(wheel_file)])
        updater.execute([py, "-c", "import cv2, numpy, serial, yaml; "
                         "from small_item_classifier.config import load_config; "
                         "from small_item_classifier.runtime import make_classifier; "
                         "load_config(" + repr(updater.cfg["app_config"]) + ")"])
        updater.execute([py, "-m", "compileall", "-q", str(release / "src")])
        shutil.rmtree(wheels)
        atomic_json(marker, {
            "commit": sha,
            "pyproject_sha256": digest((release / "pyproject.toml").read_bytes()),
            "wheel_sha256": manifest["wheel_sha256"],
            "source": "ssh-bundle",
        })
    except Exception:
        shutil.rmtree(release)
        raise
    return sha


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle", type=Path, required=True)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    parser.add_argument("--ack-idle", action="store_true")
    args = parser.parse_args(argv)
    try:
        os.umask(0o022)  # ensure the classifier service can traverse new releases
        if os.geteuid() != 0:
            raise UpdateError("run with sudo on the Pi")
        if not args.ack_idle:
            raise UpdateError("activation requires --ack-idle after MCU/motors are made safe")
        manifest, source, wheel = read_bundle(args.bundle)
        updater = Updater(load_config(args.config))
        updater.root.mkdir(parents=True, exist_ok=True)
        with (updater.root / "update.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if updater.read_state().get("transaction"):
                raise UpdateError("pending activation; run sudo classifier-update recover")
            if updater.release_id(updater.current) == manifest["commit"]:
                result = {"changed": False, "current": manifest["commit"]}
            else:
                sha = prepare(updater, manifest, source, wheel)
                result = updater.activate(sha, ack_idle=True)
        print(json.dumps(result, indent=2))
        return 0
    except (OSError, ValueError, UpdateError, subprocess.SubprocessError,
            tarfile.TarError, zipfile.BadZipFile) as exc:
        print(f"offline deployment error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

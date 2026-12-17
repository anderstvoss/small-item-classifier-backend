#!/usr/bin/env python3
"""Pull, build and deploy a committed classifier release to an offline Pi via SSH.

The Pi needs only SSH, Python/pip/venv and its existing application dependencies.
Host-side building never invokes rpi-image-gen or builds a new SD image.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile

REPO = Path(__file__).resolve().parent.parent
SSH_TEMP_RE = re.compile(r"^/tmp/sic-deploy\.[A-Za-z0-9]+$")


def run(command: list[str], *, cwd: Path | None = None, capture: bool = False) -> str:
    result = subprocess.run(command, cwd=cwd, text=True,
                            stdout=subprocess.PIPE if capture else None, check=False)
    if result.returncode:
        raise RuntimeError(f"command exited {result.returncode}: {command[0]}")
    return result.stdout.strip() if capture else ""


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def tar_add_bytes(tar: tarfile.TarFile, name: str, data: bytes) -> None:
    member = tarfile.TarInfo(name)
    member.size = len(data)
    member.mode = 0o600
    tar.addfile(member, io.BytesIO(data))


def build_bundle(root: Path, output: Path, *, python: str) -> tuple[str, Path]:
    sha = run(["git", "rev-parse", "--verify", "HEAD"], cwd=root, capture=True)
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        raise RuntimeError("not a full Git commit")
    source_archive = output / "source.tar"
    run(["git", "archive", "--format=tar", "-o", str(source_archive), sha], cwd=root)
    extracted = output / "source"
    extracted.mkdir()
    # This is a trusted git archive, not an untrusted remote download.
    run(["tar", "-xf", str(source_archive), "-C", str(extracted)])
    wheel_dir = output / "wheel"
    wheel_dir.mkdir()
    run([python, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
         "--no-index", "--wheel-dir", str(wheel_dir), str(extracted)])
    wheels = list(wheel_dir.glob("*.whl"))
    if (len(wheels) != 1 or not re.fullmatch(
            r"small_item_classifier-[A-Za-z0-9_.+]+-py3-none-any\.whl", wheels[0].name)):
        raise RuntimeError("build did not produce exactly one platform-independent classifier wheel")
    wheel = wheels[0]
    manifest = {
        "format": 1, "commit": sha,
        "source_sha256": sha256(source_archive.read_bytes()),
        "wheel": wheel.name, "wheel_sha256": sha256(wheel.read_bytes()),
    }
    bundle = output / "classifier-bundle.tar.gz"
    with tarfile.open(bundle, "w:gz") as archive:
        tar_add_bytes(archive, "manifest.json",
                      (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode())
        tar_add_bytes(archive, "source.tar", source_archive.read_bytes())
        tar_add_bytes(archive, wheel.name, wheel.read_bytes())
    for name in ("offline_install.py", "classifier_update.py"):
        src = extracted / "scripts" / name
        if not src.is_file():
            raise RuntimeError(f"missing committed installer component: {name}")
        shutil.copyfile(src, output / name)
    return sha, bundle


@contextmanager
def authenticated_ssh(target: str):
    """Authenticate once, then reuse the same SSH connection for SSH and SCP.

    The private control socket is owned by a mode-0700 temporary directory.
    Subsequent channels are BatchMode-only: a dead master fails rather than
    silently opening another password-authenticated connection.
    """
    with tempfile.TemporaryDirectory(prefix="sic-deploy-ssh-") as directory:
        socket = Path(directory) / "master.sock"
        # -f backgrounds the master only after normal host-key and user auth.
        # Keep OpenSSH's existing SSH config and known_hosts verification.
        run(["ssh", "-M", "-N", "-f", "-S", str(socket),
             "-o", "ControlMaster=yes", target])
        options = ["-o", f"ControlPath={socket}", "-o", "ControlMaster=auto",
                   "-o", "BatchMode=yes"]
        try:
            yield options
        finally:
            try:
                run(["ssh", "-S", str(socket), "-O", "exit", target])
            except RuntimeError:
                print("Warning: unable to close SSH master cleanly", file=sys.stderr)


def remote_command(target: str, command: str, *, interactive: bool = False,
                   capture: bool = False, ssh_options: list[str] | None = None) -> str:
    args = ["ssh", *(ssh_options or []), "-tt" if interactive else "-T", target, command]
    return run(args, capture=capture)


def deploy(root: Path, target: str, *, python: str, pull: bool) -> None:
    # A clean tracked tree avoids inadvertently deploying something other than
    # the currently reviewed source. Untracked image artifacts are ignored.
    run(["git", "diff", "--quiet", "HEAD", "--"], cwd=root)
    if pull:
        branch = run(["git", "symbolic-ref", "--quiet", "--short", "HEAD"],
                     cwd=root, capture=True)
        if not branch:
            raise RuntimeError("a tracked branch is required for --pull; use --no-pull")
        print(f"Pulling fast-forward changes on {branch}", flush=True)
        run(["git", "pull", "--ff-only"], cwd=root)
    with tempfile.TemporaryDirectory(prefix="sic-deploy-host-") as d:
        output = Path(d)
        sha, bundle = build_bundle(root, output, python=python)
        print(f"Built pure-Python release {sha}; deploying to {target}", flush=True)
        # A single authenticated master carries every SSH command and SCP
        # transfer. Channel failure never triggers a second password prompt.
        with authenticated_ssh(target) as ssh_options:
            remote_dir = remote_command(
                target, "umask 077; mktemp -d /tmp/sic-deploy.XXXXXXXX",
                capture=True, ssh_options=ssh_options,
            ).strip()
            if not SSH_TEMP_RE.fullmatch(remote_dir):
                raise RuntimeError("unexpected temporary directory returned by remote SSH")
            try:
                for file in (bundle, output / "offline_install.py", output / "classifier_update.py"):
                    run(["scp", "-q", *ssh_options, str(file),
                         f"{target}:{remote_dir}/{file.name}"])
                # -B prevents root-owned __pycache__ from breaking temp cleanup.
                # Preserve sudo's normal policy; a sudo password, if required,
                # is separate from the one SSH login.
                remote_command(
                    target,
                    f"sudo /usr/bin/python3 -B {remote_dir}/offline_install.py "
                    f"--bundle {remote_dir}/{bundle.name} --ack-idle",
                    interactive=True, ssh_options=ssh_options,
                )
                print(f"Activated {sha} on {target}", flush=True)
            finally:
                # Directory belongs to SSH user; no recursive root deletion.
                try:
                    remote_command(
                        target,
                        f"rm -f -- {remote_dir}/classifier-bundle.tar.gz "
                        f"{remote_dir}/classifier_update.py "
                        f"{remote_dir}/offline_install.py; rmdir -- {remote_dir}",
                        ssh_options=ssh_options,
                    )
                except RuntimeError:
                    print(f"Warning: remove leftover temporary directory {remote_dir} on {target}",
                          file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", help="SSH destination, e.g. pi@192.168.1.12 or a ~/.ssh/config alias")
    parser.add_argument("--ack-idle", action="store_true",
                        help="Confirm MCU/motors are physically idle before any service restart")
    parser.add_argument("--no-pull", action="store_true",
                        help="Deploy checked-out HEAD without contacting GitHub")
    parser.add_argument("--python", default=sys.executable,
                        help="Build-host Python with pip, setuptools and wheel installed")
    args = parser.parse_args(argv)
    if not args.ack_idle:
        parser.error("--ack-idle is required; first make the MCU and motors safe")
    if args.target.startswith("-") or any(c.isspace() for c in args.target):
        parser.error("invalid SSH target")
    try:
        deploy(REPO, args.target, python=args.python, pull=not args.no_pull)
        return 0
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"deployment error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

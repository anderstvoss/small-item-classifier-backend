#!/usr/bin/env python3
"""Root-owned, fail-closed in-place updater for the Raspberry Pi appliance.

Only Git content from the configured trusted repository is executed. This
script deliberately depends on the Python standard library, not the app venv.
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

DEFAULT_CONFIG = "/etc/small-item-classifier/updater.json"
DEFAULTS = {
    "repo_url": "https://github.com/anderstvoss/small-item-classifier-backend.git",
    "ref": "refs/heads/main",
    "auth": "git",
    "token_file": None,
    "root": "/opt/small-item-classifier",
    "state_file": "/var/lib/small-item-classifier/update-state.json",
    "service": "small-item-classifier.service",
    "ready_file": "/run/small-item-classifier/classifier-ready.json",
    "app_config": "/etc/small-item-classifier/config.yaml",
    "python": "/usr/bin/python3",
    "ready_timeout_s": 90,
    "keep_releases": 3,
    "install_dependencies": False,
}
SHA_RE = re.compile(r"^[0-9a-f]{40}$")

OPERATOR_SERVICE_ENV = (
    "[Service]\n"
    "Environment=SIC_PREVIEW_FILE=/run/small-item-classifier/remote-preview.jpg\n"
    "Environment=SIC_STATE_FILE=/run/small-item-classifier/operational-state.json\n"
    "Environment=SIC_CONTROL_SOCKET=/run/small-item-classifier/control.sock\n"
    "Environment=SIC_PREVIEW_FPS=30\n"
    "RuntimeDirectory=small-item-classifier\n"
    "RuntimeDirectoryMode=0750\n"
    "ReadWritePaths=/run /var/lib/small-item-classifier/datasets\n"
)


def write_operator_unit_dropin(unit: Path, override: Path) -> bool:
    """Install only our own drop-in, refusing foreign service units/overrides."""
    if unit.is_symlink() or not unit.is_file():
        raise UpdateError("classifier service unit missing or symlinked")
    original = unit.read_text(encoding="utf-8")
    if "/opt/small-item-classifier/current/.venv/bin/small-item-classifier" not in original:
        raise UpdateError("unknown classifier service ExecStart; install operator unit manually")
    if override.exists() or override.is_symlink():
        if override.is_symlink() or override.read_text(encoding="utf-8") != OPERATOR_SERVICE_ENV:
            raise UpdateError("operator service drop-in customized; refusing to overwrite")
        return False
    override.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".sic-operator-", dir=override.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(OPERATOR_SERVICE_ENV)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, override)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return True



class UpdateError(RuntimeError):
    pass


def atomic_json(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".update-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(value, out, indent=2, sort_keys=True)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(name, 0o600)
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def load_config(path: str) -> dict:
    cfg = DEFAULTS.copy()
    file = Path(path)
    if file.exists():
        overrides = json.loads(file.read_text(encoding="utf-8"))
        if not isinstance(overrides, dict) or set(overrides) - set(DEFAULTS):
            raise UpdateError("invalid updater configuration keys")
        cfg.update(overrides)
    url = urlsplit(cfg["repo_url"])
    if url.scheme in ("http", "https"):
        if url.username or url.password or url.scheme != "https":
            raise UpdateError("use credential-free HTTPS URLs")
    elif not cfg["repo_url"].startswith("git@github.com:"):
        raise UpdateError("repo_url must use HTTPS or a GitHub SSH deploy key")
    if not re.fullmatch(r"refs/(heads|tags)/[A-Za-z0-9_.\-/]+", cfg["ref"]):
        raise UpdateError("ref must be a fully-qualified branch or tag")
    if ".." in cfg["ref"] or cfg["ref"].endswith(("/", ".lock")):
        raise UpdateError("invalid git ref")
    if cfg["auth"] not in ("git", "gh"):
        raise UpdateError("auth must be git or gh")
    if cfg["auth"] == "gh" and not cfg["repo_url"].startswith("https://"):
        raise UpdateError("gh authentication requires HTTPS")
    if not 10 <= int(cfg["ready_timeout_s"]) <= 600:
        raise UpdateError("ready_timeout_s must be 10-600")
    if not 2 <= int(cfg["keep_releases"]) <= 12:
        raise UpdateError("keep_releases must be 2-12")
    if type(cfg["install_dependencies"]) is not bool:
        raise UpdateError("install_dependencies must be a boolean")
    return cfg


def upgrade_managed_openbox_autostart(path: Path) -> bool:
    """Convert only the image's known managed GUI autostart line.

    Older conditional launchers are also migrated; never auto-launch the legacy GUI.
    """
    if path.is_symlink() or not path.is_file():
        return False
    old = ("/opt/small-item-classifier/current/.venv/bin/small-item-desktop "
           "--config /etc/small-item-classifier/config.yaml "
           "--snapshot /run/small-item-classifier/remote-preview.jpg &")
    text = path.read_text(encoding="utf-8")
    if "# Single GUI in the logged-in Openbox session" not in text:
        return False
    new = old.replace("small-item-desktop", "small-item-operator")
    conditional = (f"if [ -x /opt/small-item-classifier/current/.venv/bin/small-item-operator ]; "
                   f"then {new[:-2]}; else {old[:-2]}; fi &")
    if conditional in text:
        old = conditional
    elif old not in text:
        return False
    fd, temp = tempfile.mkstemp(prefix=".sic-gui-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text.replace(old, new))
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return True


def upgrade_managed_openbox_menu(path: Path) -> bool:
    """Migrate the known image menu without replacing custom commands."""
    if path.is_symlink() or not path.is_file():
        return False
    text = path.read_text(encoding="utf-8")
    if 'id="root-menu" label="Classifier desktop"' not in text:
        return False
    old = ("/opt/small-item-classifier/current/.venv/bin/small-item-desktop "
           "--config /etc/small-item-classifier/config.yaml "
           "--snapshot /run/small-item-classifier/remote-preview.jpg")
    new = old.replace("small-item-desktop", "small-item-operator")
    legacy = "<command>" + old + "</command>"
    command = ("sh -c 'if [ -x /opt/small-item-classifier/current/.venv/bin/small-item-operator ]; "
               f"then exec {new}; else exec {old}; fi'")
    conditional = "<command>" + command + "</command>"
    if conditional in text:
        legacy = conditional
    elif legacy not in text:
        return False
    changed = text.replace(legacy, "<command>" + new + "</command>")
    changed = changed.replace('label="Classifier live monitor and profiles"',
                              'label="Classifier GUI (live video, sorting and development)"')
    fd, temp = tempfile.mkstemp(prefix=".sic-menu-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(changed)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temp, stat.S_IMODE(path.stat().st_mode))
        os.replace(temp, path)
    finally:
        if os.path.exists(temp):
            os.unlink(temp)
    return True


class Updater:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.root = Path(cfg["root"])
        self.releases = self.root / "releases"
        self.state_file = Path(cfg["state_file"])
        self.current = self.root / "current"
        self.previous = self.root / "previous"
        self.ready_file = Path(cfg["ready_file"])

    def execute(self, argv: list[str], *, git: bool = False) -> str:
        env = os.environ.copy()
        if git:
            env["GIT_TERMINAL_PROMPT"] = "0"
            env["GIT_ASKPASS"] = "/bin/false"
            args = ["git"]
            if self.cfg["auth"] == "gh":
                if not shutil.which("gh"):
                    raise UpdateError("gh CLI is required for auth=gh")
                args += ["-c", "credential.helper=", "-c",
                         "credential.helper=!gh auth git-credential"]
                token_file = self.cfg.get("token_file")
                if token_file:
                    p = Path(token_file)
                    mode = p.stat()
                    if stat.S_IMODE(mode.st_mode) & 0o077 or (
                        os.geteuid() == 0 and mode.st_uid != 0
                    ):
                        raise UpdateError("GitHub token file must be owned by root, mode 0600")
                    env["GH_TOKEN"] = p.read_text(encoding="utf-8").strip()
                    if not env["GH_TOKEN"]:
                        raise UpdateError("GitHub token file is empty")
            argv = args + argv
        try:
            result = subprocess.run(argv, check=False, capture_output=True, text=True,
                                    env=env, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError(f"command unavailable or timed out: {argv[0]}") from exc
        if result.returncode:
            # Do not surface stderr: Git credential helpers could leak secrets.
            raise UpdateError(f"{argv[0]} failed with status {result.returncode}")
        return result.stdout.strip()

    def read_state(self) -> dict:
        if self.state_file.exists():
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        return {"transaction": None, "history": []}

    def record(self, state: dict, event: str, **details) -> None:
        state.setdefault("history", []).append(
            {"at": int(time.time()), "event": event, **details}
        )
        state["history"] = state["history"][-30:]
        atomic_json(self.state_file, state)

    def release_id(self, link: Path) -> str | None:
        if not link.is_symlink():
            return None
        resolved = link.resolve(strict=True)
        if resolved.parent != self.releases.resolve():
            raise UpdateError(f"unsafe release pointer: {link}")
        return resolved.name

    def link(self, link: Path, release_id: str) -> None:
        target = self.releases / release_id
        if not target.is_dir() or target.is_symlink():
            raise UpdateError(f"release missing: {release_id}")
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.root / f".link-{os.getpid()}"
        temporary.unlink(missing_ok=True)
        temporary.symlink_to(Path("releases") / release_id)
        os.replace(temporary, link)

    def remote_revision(self) -> str:
        output = self.execute(
            ["ls-remote", self.cfg["repo_url"], self.cfg["ref"],
             self.cfg["ref"] + "^{}"], git=True
        )
        entries = {}
        for row in output.splitlines():
            parts = row.split()
            if len(parts) == 2:
                entries[parts[1]] = parts[0]
        ref = self.cfg["ref"]
        sha = entries.get(ref + "^{}") or entries.get(ref)
        if not sha or not SHA_RE.fullmatch(sha):
            raise UpdateError(f"ref not found in GitHub repository: {ref}")
        return sha

    def status(self) -> dict:
        state = self.read_state()
        return {
            "current": self.release_id(self.current),
            "previous": self.release_id(self.previous),
            "ref": self.cfg["ref"],
            "repo_url": self.cfg["repo_url"],
            "pending_transaction": state.get("transaction"),
            "installed": sorted(
                p.name for p in self.releases.iterdir()
                if p.is_dir() and not p.name.startswith(".")
            ) if self.releases.exists() else [],
        }

    def check(self) -> dict:
        remote = self.remote_revision()
        current = self.release_id(self.current)
        return {"current": current, "remote": remote, "update_available": current != remote}

    def prepare(self, sha: str) -> Path:
        if not SHA_RE.fullmatch(sha):
            raise UpdateError("invalid git commit")
        self.releases.mkdir(parents=True, exist_ok=True)
        release = self.releases / sha
        marker = release / ".prepared.json"
        if marker.is_file():
            data = json.loads(marker.read_text(encoding="utf-8"))
            if data.get("commit") == sha and (release / ".venv/bin/small-item-classifier").exists():
                return release
        if release.exists():
            if self.release_id(self.current) == sha:
                raise UpdateError("active release is incomplete; refusing to overwrite it")
            shutil.rmtree(release)
        temp = Path(tempfile.mkdtemp(prefix=".fetch-", dir=self.releases))
        try:
            self.execute(["init", "-q", str(temp)], git=True)
            self.execute(["-C", str(temp), "remote", "add", "origin",
                          self.cfg["repo_url"]], git=True)
            self.execute(["-C", str(temp), "fetch", "--depth", "1", "origin",
                          self.cfg["ref"]], git=True)
            actual = self.execute(["-C", str(temp), "rev-parse", "FETCH_HEAD^{commit}"],
                                  git=True)
            if actual != sha:
                raise UpdateError("remote ref changed during fetch; retry update")
            self.execute(["-C", str(temp), "checkout", "-q", "--detach", sha], git=True)
            if not (temp / "pyproject.toml").is_file() or not (
                temp / "src/small_item_classifier/runtime.py"
            ).is_file():
                raise UpdateError("downloaded revision is not a classifier application")
            temp.chmod(0o755)  # mkdtemp is 0700; classifier must traverse releases
            temp.rename(release)
        finally:
            if temp.exists():
                shutil.rmtree(temp)
        try:
            py = str(release / ".venv/bin/python")
            self.execute([self.cfg["python"], "-m", "venv", "--system-site-packages",
                          str(release / ".venv")])
            install = [py, "-m", "pip", "install", "--no-build-isolation"]
            if not self.cfg["install_dependencies"]:
                install += ["--no-deps"]
            self.execute(install + [str(release)])
            if self.cfg["install_dependencies"]:
                self.execute([py, "-m", "pip", "check"])
            # Debian python3-opencv supplies cv2 without the pip distribution
            # name opencv-python-headless; test imports in APT package mode.
            self.execute([py, "-c", "import cv2, numpy, serial, yaml; "
                          "from small_item_classifier.config import load_config; "
                          "from small_item_classifier.runtime import make_classifier; "
                          "load_config(" + repr(self.cfg["app_config"]) + ")"])
            self.execute([py, "-m", "compileall", "-q", str(release / "src")])
            atomic_json(marker, {"commit": sha,
                                 "pyproject_sha256": hashlib.sha256(
                                     (release / "pyproject.toml").read_bytes()
                                 ).hexdigest()})
        except Exception:
            shutil.rmtree(release)
            raise
        return release

    def prepare_operator_service(self, release_id: str) -> None:
        """Migrate old Pi units without reflashing during an idle-approved update.

        Earlier live deployments had a working LED CLI but no state/control
        socket, leaving the old GUI unable to control the service-owned ring.
        Preserve unrelated custom systemd and OS configuration.
        """
        target = self.releases / release_id
        if not (target / "src/small_item_classifier/operator_gui.py").is_file():
            return  # Older releases must not unexpectedly migrate the unit.
        if self.cfg["service"] != "small-item-classifier.service":
            return
        unit = Path("/etc/systemd/system/small-item-classifier.service")
        if not unit.exists():
            raise UpdateError("operator update requires existing classifier systemd unit")
        datasets = Path("/var/lib/small-item-classifier/datasets")
        if not datasets.exists():
            datasets.mkdir(parents=True, mode=0o750)
            shutil.chown(datasets, user="classifier", group="classifier")
        expected = ("SIC_STATE_FILE=", "SIC_CONTROL_SOCKET=", "SIC_PREVIEW_FPS=30",
                    "ReadWritePaths=/run /var/lib/small-item-classifier/datasets")
        if all(value in unit.read_text(encoding="utf-8") for value in expected):
            return  # Fresh image already includes the complete service contract.
        override = unit.parent / "small-item-classifier.service.d/90-sic-operator.conf"
        if write_operator_unit_dropin(unit, override):
            self.execute(["systemctl", "daemon-reload"])

    def stop_service(self) -> None:
        self.execute(["systemctl", "stop", self.cfg["service"]])

    def start_service(self) -> None:
        self.execute(["systemctl", "start", "--no-block", self.cfg["service"]])

    def healthy(self) -> bool:
        state = subprocess.run(["systemctl", "is-active", "--quiet", self.cfg["service"]],
                               capture_output=True, check=False)
        if state.returncode:
            return False
        try:
            info = json.loads(self.ready_file.read_text(encoding="utf-8"))
            pid = int(self.execute(["systemctl", "show", "-p", "MainPID",
                                    "--value", self.cfg["service"]]))
            return pid > 0 and info.get("pid") == pid and info.get("ready") is True
        except (OSError, ValueError, json.JSONDecodeError, UpdateError):
            return False

    def wait_healthy(self) -> None:
        deadline = time.monotonic() + int(self.cfg["ready_timeout_s"])
        while time.monotonic() < deadline:
            if self.healthy():
                return
            time.sleep(1)
        raise UpdateError("classifier did not report camera/UART readiness before timeout")

    def activate(self, release_id: str, *, ack_idle: bool) -> dict:
        if not ack_idle:
            raise UpdateError("activation requires --ack-idle: verify the MCU/motors are safe")
        old = self.release_id(self.current)
        if old == release_id:
            return {"changed": False, "current": old}
        state = self.read_state()
        if state.get("transaction"):
            raise UpdateError("pending transaction; run recover before applying")
        state["transaction"] = {"old": old, "new": release_id, "started": int(time.time())}
        self.record(state, "activation_started", old=old, new=release_id)
        try:
            self.prepare_operator_service(release_id)
            self.stop_service()
            self.link(self.current, release_id)
            self.start_service()
            self.wait_healthy()
            if (self.releases / release_id / "src/small_item_classifier/operator_gui.py").is_file():
                # GUI migration is best-effort after the *service* passes health;
                # never take down a healthy sorter for a desktop launcher failure.
                try:
                    upgrade_managed_openbox_autostart(Path("/etc/xdg/openbox/autostart"))
                except OSError as exc:
                    self.record(state, "operator_autostart_warning", error=str(exc))
                try:
                    upgrade_managed_openbox_menu(Path("/etc/xdg/openbox/menu.xml"))
                except OSError as exc:
                    self.record(state, "operator_menu_warning", error=str(exc))
        except Exception as exc:
            # Fail closed: restore the previous known-good release.
            try:
                self.stop_service()
                if old is not None:
                    self.link(self.current, old)
                    self.start_service()
                else:
                    self.current.unlink(missing_ok=True)
            except Exception as rollback_error:
                self.record(state, "rollback_failed", old=old, new=release_id,
                            reason=str(exc), rollback_error=str(rollback_error))
                raise UpdateError("activation and rollback failed; run recover") from rollback_error
            state["transaction"] = None
            self.record(state, "activation_failed", old=old, new=release_id,
                        reason=str(exc))
            raise
        if old is not None:
            self.link(self.previous, old)
        state["transaction"] = None
        self.record(state, "activation_complete", old=old, new=release_id)
        self.prune()
        return {"changed": True, "current": release_id, "previous": old}

    def recover(self) -> dict:
        state = self.read_state()
        transaction = state.get("transaction")
        if not transaction:
            return {"recovered": False}
        old = transaction.get("old")
        self.stop_service()
        if old:
            self.link(self.current, old)
        else:
            self.current.unlink(missing_ok=True)
        # Do not start the service here: this command also runs Before= the
        # classifier during boot. systemd will launch the restored version.
        state["transaction"] = None
        self.record(state, "interrupted_activation_recovered", old=old)
        return {"recovered": True, "current": old}

    def prune(self) -> None:
        keep = {self.release_id(self.current), self.release_id(self.previous), "image-seed"}
        candidates = sorted(
            (p for p in self.releases.iterdir()
             if p.is_dir() and not p.is_symlink()
             and (p.name == "image-seed" or SHA_RE.fullmatch(p.name))),
            key=lambda p: p.stat().st_mtime, reverse=True
        )
        keep.update(p.name for p in candidates[:int(self.cfg["keep_releases"])])
        for path in candidates:
            if path.name not in keep:
                shutil.rmtree(path)

    def apply(self, ack_idle: bool) -> dict:
        if not ack_idle:
            raise UpdateError("use --ack-idle after verifying safe, idle MCU/motors")
        self.recover()
        sha = self.remote_revision()
        if sha == self.release_id(self.current):
            return {"changed": False, "current": sha}
        self.prepare(sha)
        return self.activate(sha, ack_idle=True)

    def rollback(self, ack_idle: bool) -> dict:
        self.recover()
        previous = self.release_id(self.previous)
        if not previous:
            raise UpdateError("no previous release is available")
        return self.activate(previous, ack_idle=ack_idle)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("status", "check", "history", "recover"):
        sub.add_parser(name)
    for name in ("apply", "rollback"):
        sub.add_parser(name).add_argument("--ack-idle", action="store_true")
    args = parser.parse_args(argv)
    try:
        os.umask(0o022)  # keep staged release paths accessible to classifier user
        cfg = load_config(args.config)
        updater = Updater(cfg)
        updater.root.mkdir(parents=True, exist_ok=True)
        with (updater.root / "update.lock").open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if args.command == "status":
                answer = updater.status()
            elif args.command == "check":
                answer = updater.check()
            elif args.command == "history":
                answer = updater.read_state().get("history", [])
            elif args.command == "recover":
                answer = updater.recover()
            elif args.command == "apply":
                answer = updater.apply(args.ack_idle)
            else:
                answer = updater.rollback(args.ack_idle)
        print(json.dumps(answer, indent=2))
        return 0
    except (OSError, ValueError, UpdateError, subprocess.SubprocessError) as exc:
        print(f"update error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

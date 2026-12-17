"""No-hardware regression tests for atomic Pi release activation."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "classifier_update", ROOT / "scripts/classifier_update.py"
)
assert SPEC and SPEC.loader
up = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(up)


@pytest.fixture
def updater(tmp_path: Path):
    cfg = up.DEFAULTS.copy()
    cfg.update({
        "root": str(tmp_path / "app"),
        "state_file": str(tmp_path / "state.json"),
        "ready_file": str(tmp_path / "ready.json"),
        "app_config": str(tmp_path / "config.yaml"),
        "python": sys.executable,
        "ready_timeout_s": 10,
    })
    (tmp_path / "config.yaml").write_text("{}\n")
    manager = up.Updater(cfg)
    manager.releases.mkdir(parents=True)
    return manager


def release(manager, name):
    result = manager.releases / name
    result.mkdir()
    return result


def test_default_configuration_and_ref_validation(tmp_path):
    config = tmp_path / "updater.json"
    config.write_text(json.dumps({"ref": "refs/heads/main"}))
    assert up.load_config(str(config))["ref"] == "refs/heads/main"
    config.write_text(json.dumps({"ref": "refs/heads/../bad"}))
    with pytest.raises(up.UpdateError):
        up.load_config(str(config))
    config.write_text(json.dumps({"repo_url": "https://abc:password@github.com/a/b"}))
    with pytest.raises(up.UpdateError):
        up.load_config(str(config))


def test_seed_release_status(updater):
    release(updater, "image-seed")
    updater.link(updater.current, "image-seed")
    assert updater.status()["current"] == "image-seed"
    assert updater.status()["previous"] is None


def test_activation_success_preserves_external_config(updater, monkeypatch):
    release(updater, "image-seed")
    release(updater, "a" * 40)
    updater.link(updater.current, "image-seed")
    monkeypatch.setattr(updater, "stop_service", lambda: None)
    monkeypatch.setattr(updater, "start_service", lambda: None)
    monkeypatch.setattr(updater, "wait_healthy", lambda: None)
    result = updater.activate("a" * 40, ack_idle=True)
    assert result["changed"] is True
    assert updater.release_id(updater.current) == "a" * 40
    assert updater.release_id(updater.previous) == "image-seed"
    assert Path(updater.cfg["app_config"]).read_text() == "{}\n"
    assert updater.read_state()["transaction"] is None


def test_failed_activation_rolls_back(updater, monkeypatch):
    release(updater, "image-seed")
    release(updater, "b" * 40)
    updater.link(updater.current, "image-seed")
    calls = []
    monkeypatch.setattr(updater, "stop_service", lambda: calls.append("stop"))
    monkeypatch.setattr(updater, "start_service", lambda: calls.append("start"))

    def failure():
        raise up.UpdateError("health check failed")

    monkeypatch.setattr(updater, "wait_healthy", failure)
    with pytest.raises(up.UpdateError, match="health"):
        updater.activate("b" * 40, ack_idle=True)
    assert updater.release_id(updater.current) == "image-seed"
    assert calls == ["stop", "start", "stop", "start"]
    assert updater.read_state()["transaction"] is None
    assert updater.read_state()["history"][-1]["event"] == "activation_failed"


def test_refuses_activation_without_idle_ack(updater):
    release(updater, "image-seed")
    with pytest.raises(up.UpdateError, match="ack-idle"):
        updater.activate("image-seed", ack_idle=False)


def test_boot_recovery_restores_previous_release(updater, monkeypatch):
    release(updater, "image-seed")
    release(updater, "c" * 40)
    updater.link(updater.current, "c" * 40)
    state = updater.read_state()
    state["transaction"] = {"old": "image-seed", "new": "c" * 40}
    up.atomic_json(updater.state_file, state)
    monkeypatch.setattr(updater, "stop_service", lambda: None)
    assert updater.recover()["recovered"] is True
    assert updater.release_id(updater.current) == "image-seed"
    assert updater.recover()["recovered"] is False


def test_prepared_release_fetches_an_exact_commit(updater, tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    subprocess.run(["git", "init", "-q", str(source)], check=True)
    subprocess.run(["git", "-C", str(source), "config", "user.email", "tester@example.org"], check=True)
    subprocess.run(["git", "-C", str(source), "config", "user.name", "Tester"], check=True)
    (source / "pyproject.toml").write_text("[build-system]\nrequires=[]\n")
    runtime = source / "src/small_item_classifier/runtime.py"
    runtime.parent.mkdir(parents=True)
    runtime.write_text("# fixture\n")
    subprocess.run(["git", "-C", str(source), "add", "."], check=True)
    subprocess.run(["git", "-C", str(source), "commit", "-qm", "fixture"], check=True)
    branch = subprocess.check_output(
        ["git", "-C", str(source), "symbolic-ref", "--short", "HEAD"], text=True
    ).strip()
    sha = subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"], text=True).strip()
    updater.cfg["repo_url"] = str(source)
    updater.cfg["ref"] = "refs/heads/" + branch
    assert updater.remote_revision() == sha
    real_execute = updater.execute

    def substitute_build(argv, *, git=False):
        if git:
            return real_execute(argv, git=True)
        if argv[1:3] == ["-m", "venv"]:
            venv = Path(argv[-1])
            (venv / "bin").mkdir(parents=True)
            (venv / "bin/small-item-classifier").write_text("fixture")
        return ""

    monkeypatch.setattr(updater, "execute", substitute_build)
    result = updater.prepare(sha)
    assert result.name == sha
    assert (result / ".prepared.json").exists()
    assert updater.prepare(sha) == result


def test_prune_retains_active_and_previous(updater):
    for name in ["image-seed", "d" * 40, "e" * 40, "f" * 40]:
        release(updater, name)
    updater.link(updater.current, "image-seed")
    updater.link(updater.previous, "d" * 40)
    updater.cfg["keep_releases"] = 2
    updater.prune()
    assert (updater.releases / "image-seed").exists()
    assert (updater.releases / ("d" * 40)).exists()


def test_managed_operator_systemd_dropin_is_safe_and_repeatable(tmp_path):
    unit = tmp_path / "small-item-classifier.service"
    unit.write_text(
        "[Service]\nExecStart=/opt/small-item-classifier/current/.venv/bin/"
        "small-item-classifier --config /etc/small-item-classifier/config.yaml\n"
    )
    override = tmp_path / "dropins/90-sic-operator.conf"
    assert up.write_operator_unit_dropin(unit, override)
    content = override.read_text()
    assert "Environment=SIC_CONTROL_SOCKET=" in content
    assert "Environment=SIC_STATE_FILE=" in content
    assert "ReadWritePaths=/run /var/lib/small-item-classifier/datasets" in content
    assert up.write_operator_unit_dropin(unit, override) is False
    override.write_text("# user-customized\n")
    with pytest.raises(up.UpdateError, match="customized"):
        up.write_operator_unit_dropin(unit, override)


def test_operator_migration_refuses_foreign_systemd_unit(tmp_path):
    unit = tmp_path / "service"
    unit.write_text("[Service]\nExecStart=/usr/bin/other-service\n")
    with pytest.raises(up.UpdateError, match="unknown classifier"):
        up.write_operator_unit_dropin(unit, tmp_path / "out.conf")


def test_managed_openbox_autostart_migrates_to_operator_only(tmp_path):
    auto = tmp_path / "autostart"
    auto.write_text(
        "# Single GUI in the logged-in Openbox session; camera remains owned by systemd.\n"
        "/opt/small-item-classifier/current/.venv/bin/small-item-desktop "
        "--config /etc/small-item-classifier/config.yaml "
        "--snapshot /run/small-item-classifier/remote-preview.jpg &\n"
    )
    assert up.upgrade_managed_openbox_autostart(auto)
    text = auto.read_text()
    assert "small-item-operator" in text
    assert "small-item-desktop" not in text
    assert "fi &" not in text
    assert up.upgrade_managed_openbox_autostart(auto) is False


def test_custom_openbox_autostart_is_never_modified(tmp_path):
    auto = tmp_path / "autostart"
    original = "small-item-desktop --config customized-config.yaml &\n"
    auto.write_text(original)
    assert not up.upgrade_managed_openbox_autostart(auto)
    assert auto.read_text() == original


def test_managed_openbox_menu_migration(tmp_path):
    import xml.etree.ElementTree as ET
    menu = tmp_path / "menu.xml"
    menu.write_text('<openbox_menu><menu id="root-menu" label="Classifier desktop">'
                    '<item label="Classifier live monitor and profiles"><action name="Execute">'
                    '<command>/opt/small-item-classifier/current/.venv/bin/small-item-desktop '
                    '--config /etc/small-item-classifier/config.yaml '
                    '--snapshot /run/small-item-classifier/remote-preview.jpg</command>'
                    '</action></item><item label="Custom"><action name="Execute">'
                    '<command>xterm</command></action></item></menu></openbox_menu>')
    assert up.upgrade_managed_openbox_menu(menu)
    commands = [node.text for node in ET.parse(menu).iter("command")]
    assert "small-item-operator" in commands[0]
    assert "small-item-desktop" not in commands[0]
    assert commands[1] == "xterm"
    assert not up.upgrade_managed_openbox_menu(menu)


def test_existing_conditional_autostart_migrates_to_operator_only(tmp_path):
    auto = tmp_path / "autostart"
    root = "/opt/small-item-classifier/current/.venv/bin/"
    args = " --config /etc/small-item-classifier/config.yaml --snapshot /run/small-item-classifier/remote-preview.jpg"
    new = root + "small-item-operator"
    old = root + "small-item-desktop"
    auto.write_text("# Single GUI in the logged-in Openbox session\n"
                    f"if [ -x {new} ]; then {new}{args}; else {old}{args}; fi &\n")
    assert up.upgrade_managed_openbox_autostart(auto)
    assert auto.read_text().splitlines()[-1] == new + args + " &"
    assert not up.upgrade_managed_openbox_autostart(auto)

def test_existing_conditional_menu_migrates_to_operator_only(tmp_path):
    menu = tmp_path / "menu.xml"
    root = "/opt/small-item-classifier/current/.venv/bin/"
    args = " --config /etc/small-item-classifier/config.yaml --snapshot /run/small-item-classifier/remote-preview.jpg"
    new = root + "small-item-operator"
    old = root + "small-item-desktop"
    menu.write_text('<openbox_menu><menu id="root-menu" label="Classifier desktop">'
                    f"<item><action><command>sh -c 'if [ -x {new} ]; then exec {new}{args}; else exec {old}{args}; fi'</command></action></item>"
                    '</menu></openbox_menu>')
    assert up.upgrade_managed_openbox_menu(menu)
    assert f"<command>{new}{args}</command>" in menu.read_text()
    assert not up.upgrade_managed_openbox_menu(menu)


def test_failed_rollback_retains_recovery_journal(updater, monkeypatch):
    release(updater, "image-seed")
    release(updater, "a" * 40)
    updater.link(updater.current, "image-seed")
    monkeypatch.setattr(updater, "stop_service", lambda: None)

    def failed_start():
        raise up.UpdateError("start failed")

    monkeypatch.setattr(updater, "start_service", failed_start)
    with pytest.raises(up.UpdateError, match="rollback failed"):
        updater.activate("a" * 40, ack_idle=True)
    assert updater.read_state()["transaction"]["old"] == "image-seed"
    assert updater.read_state()["history"][-1]["event"] == "rollback_failed"
    assert updater.recover()["recovered"] is True
    assert updater.release_id(updater.current) == "image-seed"


def test_failed_first_activation_removes_current_link(updater, monkeypatch):
    release(updater, "a" * 40)
    monkeypatch.setattr(updater, "stop_service", lambda: None)
    monkeypatch.setattr(updater, "start_service", lambda: None)

    def failed_health():
        raise up.UpdateError("not ready")

    monkeypatch.setattr(updater, "wait_healthy", failed_health)
    with pytest.raises(up.UpdateError, match="not ready"):
        updater.activate("a" * 40, ack_idle=True)
    assert updater.release_id(updater.current) is None
    assert updater.read_state()["transaction"] is None

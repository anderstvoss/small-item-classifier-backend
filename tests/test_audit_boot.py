"""Test final-image boot mapping logic without root or a physical disk."""
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "audit_boot", Path(__file__).resolve().parents[1] / "image/audit-boot.py"
)
audit_boot = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(audit_boot)


@pytest.mark.parametrize("root_arg", ["PARTUUID=1234abcd-02", "UUID=root-uuid", "LABEL=rootfs"])
def test_audit_maps_root_to_actual_partition(tmp_path, monkeypatch, root_arg):
    image = tmp_path / "test.img"
    with image.open("wb") as stream:
        stream.truncate(1024 * 1024)
    table = {"label": "dos", "id": "0x1234abcd", "sectorsize": 512,
             "partitions": [{"start": 32, "size": 128}, {"start": 160, "size": 512}]}

    def fake_run(*cmd):
        if cmd[0] == "sfdisk":
            return json.dumps({"partitiontable": table})
        if cmd[0] == "blkid":
            name = cmd[cmd.index("-s") + 1]
            return {"TYPE": "vfat" if cmd[cmd.index("-O") + 1] == str(32 * 512) else "ext4",
                    "UUID": "root-uuid", "LABEL": "rootfs"}[name]
        if "::/cmdline.txt" in cmd:
            return "console=tty1 root=" + root_arg + " rootwait"
        if "::/config.txt" in cmd:
            return "arm_64bit=1\n"
        raise AssertionError(cmd)

    monkeypatch.setattr(audit_boot, "run", fake_run)
    monkeypatch.setattr(audit_boot.subprocess, "run",
                        lambda *a, **k: SimpleNamespace(returncode=0))
    report = audit_boot.audit(image)
    assert report["root_partuuid"] == "1234abcd-02"
    assert report["root_argument"] == root_arg


def test_mbr_and_gpt_partition_ids():
    assert audit_boot.partition_id({"label": "dos", "id": "0x1234"}, {}, 2) == "00001234-02"
    assert audit_boot.partition_id({"label": "gpt"}, {"uuid": "ABCD-1234"}, 2) == "abcd-1234"


def test_stock_compatible_image_configuration():
    import yaml

    config = Path(__file__).resolve().parents[1] / "image/config/classifier.yaml"
    data = yaml.safe_load(config.read_text())
    assert data["image"]["layer"] == "image-rpios"
    assert data["image"]["devid_scheme"] == "partuuid"

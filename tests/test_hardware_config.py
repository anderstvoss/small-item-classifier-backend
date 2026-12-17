import json
from pathlib import Path

import pytest

from small_item_classifier.config import load_config

# Load the utility directly rather than putting build tools into the Pi package.
import importlib.util
ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("render_hardware", ROOT / "tools/render_hardware.py")
hardware = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hardware)


def test_defaults_match_pi4_uart():
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    pi, mcu = hardware.validate(data)
    assert (pi["uart_tx_bcm"], pi["uart_rx_bcm"]) == (14, 15)
    assert pi["wake_bcm"] == 3
    assert pi["led_data_bcm"] == 10
    assert "GPIO8" in mcu["uart_tx"]
    assert load_config()["serial"]["port"] == "/dev/serial0"


@pytest.mark.parametrize("field,value", [
    ("wake_bcm", 5),
    ("uart_tx_bcm", 2),
    ("boot_ok_bcm", 14),
    ("shutdown_bcm", 3),
    ("shutdown_bcm", 23),
    ("boot_ok_bcm", True),
    ("led_data_bcm", 18),
    ("led_data_bcm", True),
])
def test_reject_unsafe_pin_configs(field, value):
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["pi"][field] = value
    with pytest.raises(ValueError):
        hardware.validate(data)


@pytest.mark.parametrize("board", sorted(hardware.MCU))
def test_all_mcu_profiles_render(board):
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["mcu_board"] = board
    files = hardware.outputs(data)
    assert board in files["docs/generated-wiring.md"]
    assert "GPIO14 / physical 8" in files["docs/generated-wiring.md"]


def test_pin_change_reconfigures_firmware_and_boot_service():
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["pi"].update({"boot_ok_bcm": 24, "shutdown_bcm": 22})
    files = hardware.outputs(data)
    assert "gpio_pin=22" in files["image/layer/sic-boot.d/for/rpi-boot-firmware/config.txt.d/90-sic-boot"]
    assert "dtparam=spi=on" in files["image/layer/sic-boot.d/for/rpi-boot-firmware/config.txt.d/90-sic-boot"]
    assert "CLASSIFIER_BOOT_OK_GPIO=24" in files["image/rootfs-overlay/etc/default/small-item-boot-ok"]


def test_configurator_generated_files_are_current():
    hardware.render(ROOT / "configs/hardware.json", ROOT, check=True)


def test_mcu_pin_remap_is_reflected_in_wiring():
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["mcu_pin_overrides"]["feather_esp32_v2"] = {
        "boot_ok": 25, "wake": 33, "shutdown": 32,
    }
    wiring = hardware.outputs(data)["docs/generated-wiring.md"]
    assert "A1 / GPIO25 (input)" in wiring


@pytest.mark.parametrize("value", [12, 7, 8, 34])
def test_esp32_rejects_strapping_uart_or_input_only_for_wake(value):
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["mcu_pin_overrides"]["feather_esp32_v2"]["wake"] = value
    with pytest.raises(ValueError):
        hardware.validate(data)


def test_mcu_pin_collisions_are_rejected():
    data = json.loads((ROOT / "configs/hardware.json").read_text())
    data["mcu_pin_overrides"]["feather_esp32_v2"] = {"wake": 27}
    with pytest.raises(ValueError, match="distinct"):
        hardware.validate(data)

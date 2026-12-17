"""Render Pi4 boot firmware GPIO overlay, boot-ready service and board wiring.

Usage: python tools/render_hardware.py [--config configs/hardware.json]
       python tools/render_hardware.py --check
Only Pi UART0 on BCM14/15 is currently implemented. Pi firmware wake is
restricted to BCM3, and the camera connects by CSI, not GPIO.
"""
import argparse
import json
from pathlib import Path


PHYSICAL = {
    2: 3, 3: 5, 4: 7, 5: 29, 6: 31, 7: 26, 8: 24, 9: 21,
    10: 19, 11: 23, 12: 32, 13: 33, 14: 8, 15: 10, 16: 36,
    17: 11, 18: 12, 19: 35, 20: 38, 21: 40, 22: 15, 23: 16,
    24: 18, 25: 22, 26: 37, 27: 13,
}
# Exclude Pi 4 hardware-reserved and default bus pins, UART and wake pins.
SAFE_CONTROL_GPIO = {4, 5, 6, 12, 13, 16, 17, 18, 19, 20, 21,
                     22, 23, 24, 25, 26, 27}
MCU = {
    "feather_esp32_v2": {
        "uart_tx": "TX / GPIO8 (Serial1)", "uart_rx": "RX / GPIO7 (Serial1)",
        "boot_ok": "D27 / GPIO27 (input)", "wake": "D33 / GPIO33 (open-drain)",
        "shutdown": "D32 / GPIO32 (open-drain)",
    },
    "pico_rp2040": {
        "uart_tx": "GP0 / UART0 TX", "uart_rx": "GP1 / UART0 RX",
        "boot_ok": "GP2 (input)", "wake": "GP3 (open-drain)",
        "shutdown": "GP4 (open-drain)",
    },
    "feather_rp2040": {
        "uart_tx": "TX / GP0 (UART0 TX)", "uart_rx": "RX / GP1 (UART0 RX)",
        "boot_ok": "D5 / GP7 (input)", "wake": "D6 / GP8 (open-drain)",
        "shutdown": "D9 / GP9 (open-drain)",
    },
}

# Additional board GPIOs available for reassigning MCU-side status/power lines.
# Pi image cannot reconfigure MCU firmware: the chosen pins must match its build.
MCU_CONTROL_PINS = {
    "feather_esp32_v2": {
        4: "A5 / GPIO4", 25: "A1 / GPIO25", 26: "A0 / GPIO26",
        27: "D27 / GPIO27", 32: "D32 / GPIO32", 33: "D33 / GPIO33",
    },
    "pico_rp2040": {pin: f"GP{pin}" for pin in range(2, 23)},
    "feather_rp2040": {
        7: "D5 / GP7", 8: "D6 / GP8", 9: "D9 / GP9",
        10: "D10 / GP10", 11: "D11 / GP11",
        12: "D12 / GP12", 13: "D13 / GP13",
        24: "D24 / GP24", 25: "D25 / GP25",
    },
}


def validate(config: dict) -> tuple[dict, dict]:
    if config.get("board") != "raspberry_pi_4":
        raise ValueError("this builder only supports raspberry_pi_4")
    if config.get("camera_connector") != "CSI0_15_PIN":
        raise ValueError("Pi4 Camera Module 2 must use CSI0 15-pin connector")
    pi = config["pi"]
    if type(pi.get("uart_tx_bcm")) is not int or type(pi.get("uart_rx_bcm")) is not int:
        raise ValueError("Pi UART pins must be integer BCM GPIO numbers")
    if (pi["uart_tx_bcm"], pi["uart_rx_bcm"]) != (14, 15):
        raise ValueError("only PL011 UART0 on BCM14/15 is supported by this image; alternative UARTs require a DT overlay")
    if type(pi.get("led_data_bcm")) is not int or pi["led_data_bcm"] != 10:
        raise ValueError("Pi WS2812B SPI0 MOSI data must use BCM10 (header pin 19)")
    if pi.get("wake_bcm") != 3 or type(pi["wake_bcm"]) is not int:
        raise ValueError("Pi4 wake-from-halt requires BCM3; this pin is not freely remappable")
    for name in ("boot_ok_bcm", "shutdown_bcm"):
        value = pi.get(name)
        if type(value) is not int or value not in SAFE_CONTROL_GPIO:
            raise ValueError(f"{name} must be a safe, exposed BCM GPIO: {sorted(SAFE_CONTROL_GPIO)}")
    pins = [pi[key] for key in ("uart_tx_bcm", "uart_rx_bcm", "led_data_bcm",
                                 "boot_ok_bcm", "wake_bcm", "shutdown_bcm")]
    if len(set(pins)) != len(pins):
        raise ValueError("Pi GPIO signals may not share pins")
    board_name = config["mcu_board"]
    if board_name not in MCU:
        raise ValueError(f"unsupported MCU board profile: {board_name}")
    mcu = dict(MCU[board_name])
    default_controls = {
        "feather_esp32_v2": {"boot_ok": 27, "wake": 33, "shutdown": 32},
        "pico_rp2040": {"boot_ok": 2, "wake": 3, "shutdown": 4},
        "feather_rp2040": {"boot_ok": 7, "wake": 8, "shutdown": 9},
    }[board_name]
    custom = (config.get("mcu_pin_overrides") or {}).get(board_name, {})
    if not isinstance(custom, dict) or set(custom) - {"boot_ok", "wake", "shutdown"}:
        raise ValueError("only MCU status/power lines can be remapped; UART pins follow board's hardware serial")
    controls = {**default_controls, **custom}
    if any(type(v) is not int for v in controls.values()) or len(set(controls.values())) != 3:
        raise ValueError("MCU status/power signals must use three distinct integer GPIO pins")
    for signal, pin in custom.items():
        options = MCU_CONTROL_PINS[board_name]
        if type(pin) is not int or pin not in options:
            raise ValueError(f"{board_name}.{signal} requires a usable exposed pin: {sorted(options)}")
        qualifier = "input" if signal == "boot_ok" else "open-drain"
        mcu[signal] = f"{options[pin]} ({qualifier})"
    return pi, mcu


def outputs(config: dict) -> dict[str, str]:
    pi, mcu = validate(config)
    out = {}
    shutdown = pi["shutdown_bcm"]
    boot_ok = pi["boot_ok_bcm"]
    out["image/layer/sic-boot.d/for/rpi-boot-firmware/config.txt.d/90-sic-boot"] = (
        "# Generated by tools/render_hardware.py from configs/hardware.json\n"
        "# Pi4 CSI0 camera does not occupy GPIO header pins.\n"
        "enable_uart=1\n"
        "dtparam=spi=on\n"
        "dtoverlay=disable-bt\n"
        f"dtoverlay=gpio-shutdown,gpio_pin={shutdown},active_low=1,gpio_pull=up\n"
        "dtoverlay=\n"
        "[all]\n"
        "# Fixed Pi 4 core clock for deterministic WS2812B SPI timing.\n"
        "core_freq=500\n"
        "core_freq_min=500\n"
    )
    out["image/rootfs-overlay/etc/default/small-item-boot-ok"] = (
        "# Generated from configs/hardware.json; consumed by systemd EnvironmentFile\n"
        f"CLASSIFIER_BOOT_OK_GPIO={boot_ok}\n"
        "CLASSIFIER_GPIOCHIP=/dev/gpiochip0\n"
    )
    out["docs/generated-wiring.md"] = (
        "# Raspberry Pi 4 and MCU wiring (generated)\n\n"
        "Edit `configs/hardware.json`, then run `python tools/render_hardware.py`. "
        "Do not edit this document by hand.\n\n"
        "Pi Camera Module 2: the **15-pin CSI camera ribbon connector**, "
        "not 40-pin GPIO.\n\n"
        "| Connection | Pi BCM / header | MCU pin |\n"
        "|---|---|---|\n"
        f"| Pi TX to MCU RX | GPIO14 / physical 8 | {mcu['uart_rx']} |\n"
        f"| MCU TX to Pi RX | GPIO15 / physical 10 | {mcu['uart_tx']} |\n"
        f"| Pi BOOT_OK to MCU input | GPIO{boot_ok} / physical {PHYSICAL[boot_ok]} | {mcu['boot_ok']} |\n"
        f"| MCU PWR_ON to Pi wake | GPIO3 / physical 5 | {mcu['wake']} |\n"
        f"| MCU PWR_OFF to Pi shutdown | GPIO{shutdown} / physical {PHYSICAL[shutdown]} | {mcu['shutdown']} |\n"
        "| Pi WS2812B ring data (SPI0 MOSI) | GPIO10 / physical 19 | 74AHCT125 level shifter to DIN |\n"
        "| Common signal ground | physical 6 | GND |\n\n"
        f"**MCU target:** `{config['mcu_board']}`. "
        "Both devices use 3.3 V logic. MCU wake/shutdown outputs must be "
        "open-drain, short low pulses. Do not drive the Pi's pins high from "
        "another powered board, and do not connect a 5 V output. "
        "Pi BOOT_OK requires a defined low level at the MCU while the Pi "
        "is off (for example, a suitable pull-down).\n\n"
        "Pi wake-from-halt on GPIO3 depends on EEPROM `WAKE_ON_GPIO=1` "
        "and an always-powered Pi 5 V rail. BCM3 shares the I2C SDA pin; "
        "do not connect I2C devices to this wake line. "
        "Pi UART uses `/dev/serial0` with the Bluetooth overlay disabled; "
        "MCU connects UART TX and RX crossed. "
        "The MCU board choice only changes the wiring guide: MCU firmware "
        "must configure its own pins accordingly.\n\n"
        "The 12-pixel WS2812B ring uses SPI0 MOSI GPIO10 only; SCLK, MISO and CE0 "
        "are not wired to the LEDs. Connect the ring to a regulated 5 V supply "
        "(up to ~0.72 A at full white) with Pi and LED grounds tied together. "
        "Use a 5 V-powered 74AHCT125 level shifter and 330-470 ohm series "
        "data resistor. Add bulk capacitance near the ring. Never feed 5 V "
        "into a Pi GPIO. See [lighting setup](lighting.md).\n"
    )
    return out


def render(config_path: Path, root: Path, check: bool = False) -> None:
    config = json.loads(config_path.read_text(encoding="utf-8"))
    for relative, content in outputs(config).items():
        file = root / relative
        if check:
            if not file.is_file() or file.read_text(encoding="utf-8") != content:
                raise ValueError(f"{relative} is missing/stale: run tools/render_hardware.py")
        else:
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content, encoding="utf-8")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    root_default = Path(__file__).resolve().parent.parent
    p.add_argument("--repo-root", type=Path, default=root_default)
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--check", action="store_true")
    args = p.parse_args()
    root = args.repo_root.resolve()
    render(args.config or root / "configs/hardware.json", root, args.check)


if __name__ == "__main__":
    main()

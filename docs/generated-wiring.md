# Raspberry Pi 4 and MCU wiring (generated)

Edit `configs/hardware.json`, then run `python tools/render_hardware.py`. Do not edit this document by hand.

Pi Camera Module 2: the **15-pin CSI camera ribbon connector**, not 40-pin GPIO.

| Connection | Pi BCM / header | MCU pin |
|---|---|---|
| Pi TX to MCU RX | GPIO14 / physical 8 | RX / GPIO7 (Serial1) |
| MCU TX to Pi RX | GPIO15 / physical 10 | TX / GPIO8 (Serial1) |
| Pi BOOT_OK to MCU input | GPIO23 / physical 16 | D27 / GPIO27 (input) |
| MCU PWR_ON to Pi wake | GPIO3 / physical 5 | D33 / GPIO33 (open-drain) |
| MCU PWR_OFF to Pi shutdown | GPIO17 / physical 11 | D32 / GPIO32 (open-drain) |
| Pi WS2812B ring data (SPI0 MOSI) | GPIO10 / physical 19 | 74AHCT125 level shifter to DIN |
| Common signal ground | physical 6 | GND |

**MCU target:** `feather_esp32_v2`. Both devices use 3.3 V logic. MCU wake/shutdown outputs must be open-drain, short low pulses. Do not drive the Pi's pins high from another powered board, and do not connect a 5 V output. Pi BOOT_OK requires a defined low level at the MCU while the Pi is off (for example, a suitable pull-down).

Pi wake-from-halt on GPIO3 depends on EEPROM `WAKE_ON_GPIO=1` and an always-powered Pi 5 V rail. BCM3 shares the I2C SDA pin; do not connect I2C devices to this wake line. Pi UART uses `/dev/serial0` with the Bluetooth overlay disabled; MCU connects UART TX and RX crossed. The MCU board choice only changes the wiring guide: MCU firmware must configure its own pins accordingly.

The 12-pixel WS2812B ring uses SPI0 MOSI GPIO10 only; SCLK, MISO and CE0 are not wired to the LEDs. Connect the ring to a regulated 5 V supply (up to ~0.72 A at full white) with Pi and LED grounds tied together. Use a 5 V-powered 74AHCT125 level shifter and 330-470 ohm series data resistor. Add bulk capacitance near the ring. Never feed 5 V into a Pi GPIO. See [lighting setup](lighting.md).

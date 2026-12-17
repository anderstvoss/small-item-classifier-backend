"""Hold BOOT_OK GPIO23 high while the multi-user boot milestone is active.

Requires libgpiod Python v2 and a Pi4 GPIO line device (default gpiochip0).
A pull-down at the MCU input defines the inactive state while the Pi is off.
"""
import os
import signal
import time


def main():
    import gpiod
    from gpiod.line import Direction, Value
    chip = os.getenv("CLASSIFIER_GPIOCHIP", "/dev/gpiochip0")
    line = int(os.getenv("CLASSIFIER_BOOT_OK_GPIO", "23"))
    alive = True

    def stop(_signum, _frame):
        nonlocal alive
        alive = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    with gpiod.request_lines(
        chip, consumer="small-item-boot-ok",
        config={line: gpiod.LineSettings(direction=Direction.OUTPUT,
                                        output_value=Value.INACTIVE)},
    ) as request:
        request.set_value(line, Value.ACTIVE)
        try:
            while alive:
                time.sleep(0.2)
        finally:
            request.set_value(line, Value.INACTIVE)


if __name__ == "__main__":
    main()

"""Independent WS2812B test; stop the appliance service first."""
import argparse
import signal
import time

from .lighting import WS2812Ring


def cycle(ring, brightness, seconds, cycles, sleep=time.sleep):
    states = [
        ("Red", (brightness, 0, 0)),
        ("Green", (0, brightness, 0)),
        ("Blue", (0, 0, brightness)),
        ("White", (brightness,) * 3),
        ("Off", (0, 0, 0)),
    ]
    try:
        while cycles is None or cycles > 0:
            for name, rgb in states:
                print(name, rgb, flush=True)
                ring.set_rgb(rgb)
                sleep(seconds)
            if cycles is not None:
                cycles -= 1
    finally:
        ring.close()


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--brightness", type=int, default=64, help="channel value 1–255")
    p.add_argument("--seconds", type=float, default=2)
    p.add_argument("--cycles", type=int, help="positive count; default until interrupted")
    args = p.parse_args(argv)
    if not 1 <= args.brightness <= 255:
        p.error("brightness must be in [1, 255]")
    if not 0 < args.seconds <= 3600 or (args.cycles is not None and args.cycles < 1):
        p.error("seconds must be in (0, 3600], cycles must be positive")
    def interrupted(_signum, _frame):
        raise KeyboardInterrupt
    previous = signal.signal(signal.SIGTERM, interrupted)
    try:
        cycle(WS2812Ring(12), args.brightness, args.seconds, args.cycles)
    except KeyboardInterrupt:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""UART bench peer; no motor controls.

Run: python tools/mcu_sim.py --port /dev/ttyUSB0
For an explicitly JSON-configured Pi, add --protocol json.
A second UART device or connected simulator is required.
"""
import argparse
import json
import time


def byte_reply(uart, command, valid, timeout):
    uart.write(command)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        reply = uart.read(1)
        if not reply:
            continue
        if reply == b"E":
            raise RuntimeError(f"Pi returned E for {command.decode()}")
        if reply not in valid:
            raise RuntimeError(f"Unexpected reply {reply!r} for {command.decode()}")
        return reply
    raise TimeoutError(f"No reply for {command.decode()}")


def run_byte(uart, count):
    for _ in range(count):
        byte_reply(uart, b"P", (b"K",), 3)
        result = byte_reply(uart, b"C", tuple(bytes([n]) for n in range(48, 58)), 60)
        print(f"Classification: {result.decode()}")


def run_json(uart, count):
    uart.write(b'{"type":"hello","seq":1}\n')
    for seq in range(2, count + 2):
        uart.write((json.dumps({"type": "classify", "seq": seq}) + "\n").encode())
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            raw = uart.readline()
            if not raw:
                continue
            message = json.loads(raw)
            print(message)
            if message.get("seq") == seq and message.get("type") in ("result", "error"):
                break
        else:
            raise TimeoutError(f"no result for seq {seq}")


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--port", required=True)
    p.add_argument("--baud", type=int, default=115200)
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--protocol", choices=("byte", "json"), default="byte")
    args = p.parse_args(argv)
    if args.count < 1:
        p.error("--count must be positive")
    return args


def main():
    import serial

    args = parse_args()
    with serial.Serial(args.port, args.baud, timeout=0.1, write_timeout=1) as uart:
        if args.protocol == "byte":
            run_byte(uart, args.count)
        else:
            run_json(uart, args.count)


if __name__ == "__main__":
    main()

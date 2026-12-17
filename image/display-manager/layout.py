#!/usr/bin/python3
"""Single-seat Xorg policy: link output providers and react to topology changes."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys

XRANDR = "/usr/bin/xrandr"
STATE = Path("/run/sic-display-layout.json")
LOCK = Path("/run/sic-display-layout.lock")
PROVIDER = re.compile(
    r"Provider\s+(\d+):\s+id:\s+(0x[0-9a-f]+)\s+cap:\s+(0x[0-9a-f]+)"
    r".*?associated providers:\s*(\d+)", re.I
)
OUTPUT = re.compile(r"^(\S+)\s+(connected|disconnected|unknown connection)\b(.*)$")
GEOMETRY = re.compile(r"\b\d+x\d+[+-]\d+[+-]\d+")
# Native Pi connectors are normally HDMI-1, HDMI-2, DSI-1. EVDI providers
# usually add a GPU suffix (e.g. DVI-I-1-1, HDMI-1-1). Names are not fixed IDs.
NATIVE = re.compile(r"^(?:HDMI(?:-A)?|DSI|DP)-\d+$")


def parse_providers(text):
    return [(int(i), ident, int(cap, 16), int(associated))
            for i, ident, cap, associated in PROVIDER.findall(text)]


def provider_links(providers):
    """RandR 1.4: source output=0x1, sink output=0x2; use numeric XIDs."""
    sources = sorted(p for p in providers if p[2] & 1)
    if not sources:
        return []
    source = sources[0][1]
    return [(p[1], source) for p in providers
            if p[1] != source and p[2] & 2 and p[3] == 0]


def parse_outputs(text):
    result = {}
    for line in text.splitlines():
        match = OUTPUT.match(line)
        if match:
            name, status, detail = match.groups()
            result[name] = (status, bool(GEOMETRY.search(detail)))
    return result


def layout_args(outputs):
    """Keep native primary, extend right; select USB as primary if alone."""
    connected = sorted((n for n, (s, _) in outputs.items() if s == "connected"),
                       key=lambda n: (not bool(NATIVE.fullmatch(n)), n))
    if not connected:
        return []  # leave the headless X screen alive for later hotplug
    args = []
    for name, (status, active) in sorted(outputs.items()):
        if status == "disconnected" and active:
            args += ["--output", name, "--off"]
    for index, name in enumerate(connected):
        args += ["--output", name, "--auto"]
        if index == 0:
            args += ["--primary", "--pos", "0x0"]
        else:
            args += ["--right-of", connected[index - 1]]
    return args


def run(*args):
    return subprocess.run([XRANDR, *args], text=True, capture_output=True,
                          check=True, timeout=4).stdout


def reconcile(force=False):
    # Greeter hook and timer may overlap; do not mutate X concurrently.
    with LOCK.open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        providers = parse_providers(run("--listproviders"))
        linked = False
        link_failed = False
        for sink, source in provider_links(providers):
            try:
                run("--setprovideroutputsource", sink, source)
                linked = True
            except (subprocess.SubprocessError, OSError) as exc:
                link_failed = True
                print(f"Display provider {sink}: {exc}", file=sys.stderr)
        outputs = parse_outputs(run("--query"))
        # Only change layout on connection/provider change (or greeter reset);
        # leave manual resolution/position changes alone between hotplug events.
        signature = [sorted([p[1], p[2]] for p in providers),
                     sorted([n, s] for n, (s, _) in outputs.items())]
        try:
            previous = json.loads(STATE.read_text())
        except (OSError, ValueError):
            previous = None
        # Retry if Xorg sees a connected monitor but has not activated any
        # output yet (e.g. EDID is still arriving).
        inactive = any(s == "connected" for s, _ in outputs.values()) and not any(
            active for _, active in outputs.values())
        if force or linked or inactive or signature != previous:
            args = layout_args(outputs)
            if args:
                run(*args)
                print("Display layout applied:", " ".join(args))
        # Failed provider binding is retried on the next poll.
        if not link_failed:
            STATE.write_text(json.dumps(signature))
        elif STATE.exists():
            STATE.unlink()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--force", action="store_true", help="reapply current layout")
    opts = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run as root on the LightDM seat")
    # The timer can fire before LightDM creates its authority file. Exit
    # successfully so the next periodic activation is scheduled.
    if not os.environ.get("DISPLAY") or not Path(os.environ.get("XAUTHORITY", "")).is_file():
        return 0
    try:
        reconcile(opts.force)
    except (subprocess.SubprocessError, OSError) as exc:
        print(f"Display not ready; will retry: {exc}", file=sys.stderr)
        # A missing display/authority is normal on a headless machine.
    return 0


if __name__ == "__main__":
    sys.exit(main())

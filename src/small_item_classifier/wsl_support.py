"""WSL2 desktop preflight diagnostics (standard library only).

These checks are informative: a visible /dev/videoN does not prove that a
camera has a working V4L2 driver or usable permissions.
"""
import importlib.util
import os
from pathlib import Path
import platform


def is_wsl(*, system=None, release=None, environ=None):
    """Detect WSL without assuming an existing GUI or Windows filesystem."""
    env = os.environ if environ is None else environ
    os_name = platform.system() if system is None else system
    kernel = platform.release() if release is None else release
    return os_name == "Linux" and (
        "microsoft" in kernel.casefold()
        or bool(env.get("WSL_DISTRO_NAME"))
        or bool(env.get("WSL_INTEROP"))
    )


def video_devices(dev_dir=Path("/dev")):
    """Return available Linux V4L2 device nodes without opening a camera."""
    root = Path(dev_dir)
    return sorted(
        (p for p in root.glob("video[0-9]*")
         if p.name[5:].isdecimal()),
        key=lambda p: int(p.name[5:]),
    )


def camera_failure_hint():
    """Actionable error text only for Linux running under WSL."""
    if not is_wsl():
        return ""
    return (
        "WSL2 does not automatically expose Windows webcams as Linux "
        "/dev/videoN devices. Check 'small-item-desktop --diagnose' and "
        "'ls -l /dev/video*'. For live testing, use native Windows Python, "
        "a reachable HTTP(S)/RTSP video stream, or a verified V4L2 device "
        "with USB/IP and the required Linux camera drivers. "
        "See docs/desktop-testing.md#windows-subsystem-for-linux-wsl2."
    )


def diagnostic_lines(*, system=None, release=None, environ=None, dev_dir=Path("/dev"),
                     has_tk=None):
    """Provide WSL-aware, headless-safe configuration diagnostics.

    Does not attempt to launch a display, open a camera or modify drivers.
    """
    env = os.environ if environ is None else environ
    wsl = is_wsl(system=system, release=release, environ=env)
    if has_tk is None:
        has_tk = importlib.util.find_spec("tkinter") is not None
    nodes = video_devices(dev_dir)
    lines = [
        f"Environment: {'WSL2/WSL' if wsl else 'native/other'} "
        f"({platform.system() if system is None else system})",
        f"Tkinter module: {'installed' if has_tk else 'missing'}",
    ]
    if wsl:
        lines.extend([
            f"WSL distro: {env.get('WSL_DISTRO_NAME', 'unknown')}",
            f"DISPLAY (required for Tk/X11): {env.get('DISPLAY') or 'not set'}",
            f"WAYLAND_DISPLAY: {env.get('WAYLAND_DISPLAY') or 'not set'}",
        ])
        if not env.get("DISPLAY"):
            lines.append(
                "GUI: no DISPLAY; verify WSL2 + WSLg with 'wsl --update' "
                "on Windows, then try 'python -m tkinter'."
            )
    lines.append(
        "Linux camera nodes: " + (", ".join(map(str, nodes)) if nodes else "none")
    )
    if wsl and not nodes:
        lines.append(
            "Webcam: Windows camera access is NOT automatically forwarded to "
            "WSL; 'usbipd attach' alone does not ensure a V4L2 /dev/video node."
        )
        lines.append(
            "Use --image or --video with a Linux-visible file, "
            "--video with an HTTP(S)/RTSP stream, or run on native Windows."
        )
    elif nodes:
        lines.append("Webcam: device nodes found; check V4L2 driver and user access.")
    return lines

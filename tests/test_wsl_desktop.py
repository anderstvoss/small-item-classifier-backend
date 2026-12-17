"""WSL preflight and stream-input regressions run without GUI or hardware."""
import cv2
import numpy as np
import pytest

from small_item_classifier.desktop import main
from small_item_classifier.desktop_core import (
    SourceSpec, VideoSource, is_network_stream,
)
from small_item_classifier import wsl_support


@pytest.mark.parametrize(("system", "release", "env", "expected"), [
    ("Linux", "6.6.87.2-microsoft-standard-WSL2", {}, True),
    ("Linux", "6.6.0-generic", {"WSL_DISTRO_NAME": "Ubuntu"}, True),
    ("Linux", "6.6.0-generic", {"WSL_INTEROP": "/run/WSL"}, True),
    ("Linux", "6.6.0-generic", {}, False),
    ("Windows", "microsoft-standard-WSL2", {}, False),
])
def test_wsl_detection(system, release, env, expected):
    assert wsl_support.is_wsl(system=system, release=release,
                               environ=env) is expected


def test_wsl_diagnostic_without_display_or_camera(tmp_path):
    messages = wsl_support.diagnostic_lines(
        system="Linux", release="5.15.0-microsoft-standard-WSL2",
        environ={"WSL_DISTRO_NAME": "Ubuntu", "WAYLAND_DISPLAY": "wayland-0"},
        dev_dir=tmp_path, has_tk=False)
    text = "\n".join(messages)
    assert "WSL2/WSL" in text
    assert "DISPLAY (required for Tk/X11): not set" in text
    assert "Tkinter module: missing" in text
    assert "Linux camera nodes: none" in text
    assert "NOT automatically forwarded" in text


def test_devices_are_sorted_numerically_not_lexicographically(tmp_path):
    for name in ("video11", "video2", "video0", "videox", "video2junk"):
        (tmp_path / name).touch()
    assert [p.name for p in wsl_support.video_devices(tmp_path)] == [
        "video0", "video2", "video11",
    ]


def test_camera_failure_hint_is_contextual(monkeypatch):
    monkeypatch.setattr(wsl_support, "is_wsl", lambda: True)
    assert "WSL2" in wsl_support.camera_failure_hint()
    monkeypatch.setattr(wsl_support, "is_wsl", lambda: False)
    assert wsl_support.camera_failure_hint() == ""


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8080/camera.mjpg",
    "https://camera.example/stream",
    "rtsp://192.168.1.20/live",
])
def test_explicit_video_stream_urls_are_accepted(url):
    assert is_network_stream(url)
    assert SourceSpec("video", url).value == url


@pytest.mark.parametrize("bad_url", [
    "ftp://localhost/sample", "file:///tmp/sample.mp4", "https:/broken",
    "rtsp://", "video.mp4",
])
def test_invalid_network_urls_not_accepted(bad_url):
    assert not is_network_stream(bad_url)


def test_no_implicit_remote_image_source(tmp_path):
    with pytest.raises(FileNotFoundError):
        SourceSpec("image", "https://example.org/image.jpg")
    with pytest.raises(FileNotFoundError):
        SourceSpec("video", str(tmp_path / "nonexistent.mp4"))


def test_network_stream_decoding_is_rgb(monkeypatch):
    class FakeCapture:
        def __init__(self, device):
            assert device == "rtsp://example.org/live"
        def isOpened(self):
            return True
        def read(self):
            return True, np.array([[[1, 2, 250]]], dtype=np.uint8)  # BGR
        def release(self):
            pass
    monkeypatch.setattr(cv2, "VideoCapture", FakeCapture)
    source = VideoSource(SourceSpec("video", "rtsp://example.org/live"))
    try:
        assert source.read_rgb().tolist() == [[[250, 2, 1]]]
    finally:
        source.close()


def test_stream_failure_does_not_leak_url_credentials(monkeypatch):
    class ClosedCapture:
        def __init__(self, value):
            pass
        def isOpened(self):
            return False
        def release(self):
            pass
    monkeypatch.setattr(cv2, "VideoCapture", ClosedCapture)
    secret = "rtsp://user:password@stream.example/live?token=mykey"
    with pytest.raises(OSError, match="could not open network video stream") as error:
        VideoSource(SourceSpec("video", secret))
    assert "password" not in str(error.value)
    assert "mykey" not in str(error.value)


def test_wsl_webcam_fails_with_guidance(monkeypatch):
    class ClosedCapture:
        def __init__(self, value):
            assert value == 0
        def isOpened(self):
            return False
        def release(self):
            pass
    monkeypatch.setattr(cv2, "VideoCapture", ClosedCapture)
    monkeypatch.setattr(wsl_support, "is_wsl", lambda: True)
    with pytest.raises(OSError, match="WSL2 does not automatically expose"):
        VideoSource(SourceSpec("webcam", "0"))


def test_diagnose_cli_requires_no_window(capsys):
    assert main(["--diagnose"]) == 0
    assert "Tkinter module:" in capsys.readouterr().out

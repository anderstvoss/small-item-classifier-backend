"""Fixture-based RandR policy tests; no X server or USB hardware required."""
import runpy
import sys
from pathlib import Path

import pytest

if sys.platform != "linux":
    pytest.skip("Linux display tooling", allow_module_level=True)

module = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "image/display-manager/layout.py"))
parse_providers = module["parse_providers"]
provider_links = module["provider_links"]
parse_outputs = module["parse_outputs"]
layout_args = module["layout_args"]


def test_provider_link_uses_capabilities_and_ids():
    text = """Providers: number : 3
Provider 0: id: 0x44 cap: 0x9, Source Output, Sink Offload crtcs: 2 outputs: 2 associated providers: 0 name:modesetting
Provider 1: id: 0x81 cap: 0x2, Sink Output crtcs: 1 outputs: 1 associated providers: 0 name:modesetting
Provider 2: id: 0x92 cap: 0x4, Source Offload crtcs: 0 outputs: 0 associated providers: 0 name:render
"""
    assert provider_links(parse_providers(text)) == [("0x81", "0x44")]
    assert provider_links([(0, "0x44", 9, 1), (1, "0x81", 2, 1)]) == []
    assert provider_links([(0, "0x81", 2, 0)]) == []


def test_usb_only():
    outputs = parse_outputs("HDMI-1 disconnected (normal)\nDVI-I-1-1 connected (normal)\n")
    assert layout_args(outputs) == [
        "--output", "DVI-I-1-1", "--auto", "--primary", "--pos", "0x0"]


def test_extended_native_primary():
    outputs = parse_outputs("DVI-I-1-1 connected\nHDMI-1 connected 1920x1080+0+0\n")
    assert layout_args(outputs) == [
        "--output", "HDMI-1", "--auto", "--primary", "--pos", "0x0",
        "--output", "DVI-I-1-1", "--auto", "--right-of", "HDMI-1"]


def test_unplug_native_promotes_usb():
    outputs = parse_outputs("HDMI-1 disconnected 1920x1080+0+0\nDVI-I-1-1 connected 1024x768+1920+0\n")
    assert layout_args(outputs) == [
        "--output", "HDMI-1", "--off", "--output", "DVI-I-1-1",
        "--auto", "--primary", "--pos", "0x0"]


def test_headless_and_native_only():
    assert layout_args(parse_outputs("HDMI-1 disconnected\n")) == []
    assert layout_args(parse_outputs("HDMI-2 connected\n")) == [
        "--output", "HDMI-2", "--auto", "--primary", "--pos", "0x0"]


def test_reconcile_hotplug_and_preserve_manual_layout(tmp_path, monkeypatch):
    reconcile = module["reconcile"]
    g = reconcile.__globals__
    monkeypatch.setitem(g, "LOCK", tmp_path / "lock")
    monkeypatch.setitem(g, "STATE", tmp_path / "state")
    outputs = ["HDMI-1 connected 1920x1080+0+0\n"]
    calls = []

    def fake_run(*args):
        if args == ("--listproviders",):
            return "Provider 0: id: 0x44 cap: 0x1, Source Output crtcs: 2 outputs: 2 associated providers: 0 name:modesetting"
        if args == ("--query",):
            return outputs[0]
        calls.append(args)
        return ""

    monkeypatch.setitem(g, "run", fake_run)
    reconcile()
    assert len(calls) == 1
    # A user changes their mode, but connection topology is unchanged.
    outputs[0] = "HDMI-1 connected 1280x720+0+0\n"
    reconcile()
    assert len(calls) == 1
    outputs[0] = "HDMI-1 disconnected\nDVI-I-1-1 connected 1024x768+0+0\n"
    reconcile()
    assert calls[-1] == ("--output", "DVI-I-1-1", "--auto", "--primary", "--pos", "0x0")
    assert len(calls) == 2

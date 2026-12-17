import json
from http.server import HTTPServer
import threading
from urllib.request import Request, urlopen
from urllib.error import HTTPError

import pytest

from small_item_classifier.android_gateway import handler


def test_usb_loopback_requires_token_and_exposes_same_api(tmp_path):
    token = "a" * 32
    server = HTTPServer(("127.0.0.1", 0), handler(tmp_path, token, "127.0.0.1"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/v1/capabilities"
    try:
        with pytest.raises(HTTPError) as err:
            urlopen(url, timeout=3)
        assert err.value.code == 403
        with urlopen(Request(url, headers={"Authorization": "Bearer " + token}), timeout=3) as resp:
            result = json.load(resp)
        assert result["transport"] == "usb-adb"
        assert "apply_profile" in result["controls"]
        assert result["development_api"] is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_opt_in_usb_needs_no_token_but_rejects_browser_and_wrong_token(tmp_path):
    server = HTTPServer(("127.0.0.1", 0), handler(tmp_path, "a" * 32, "127.0.0.1", usb_no_token=True))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_port}/v1/capabilities"
    try:
        with urlopen(Request(url, headers={"X-SIC-USB": "1"}), timeout=3) as resp:
            result = json.load(resp)
        assert result["usb_no_token"] is True
        for headers in ({}, {"X-SIC-USB": "1", "Authorization": "Bearer wrong"},
                        {"X-SIC-USB": "1", "Origin": "https://example.org"},
                        {"X-SIC-USB": "1", "Host": "example.org"}):
            with pytest.raises(HTTPError) as err:
                urlopen(Request(url, headers=headers), timeout=3)
            assert err.value.code == 403
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_tokenless_cannot_be_enabled_on_ethernet(tmp_path):
    with pytest.raises(ValueError, match="loopback"):
        handler(tmp_path, "a" * 32, "10.77.0.1", usb_no_token=True)

"""Loopback-only emulator HTTP fixture. No machine hardware or runtime."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import json


class Fixture(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Authorization") != "Bearer " + "a" * 32:
            self.send_error(403)
            return
        if self.path != "/v1/capabilities":
            self.send_error(404)
            return
        raw = json.dumps({"transport": "usb-adb", "fixture": True}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


if __name__ == "__main__":
    with HTTPServer(("127.0.0.1", 8765), Fixture) as server:
        server.serve_forever()

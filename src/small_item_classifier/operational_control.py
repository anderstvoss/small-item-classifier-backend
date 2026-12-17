"""Local, group-restricted control channel for the service-owned classifier.

No camera, UART, or SPI resources are opened here. Commands are processed
synchronously by the headless runtime, so configuration swaps are serialized
with sorting requests. The Unix socket is local-only (not an HTTP endpoint).
"""
import json
import os
from pathlib import Path
import socket
import time

MAX_MESSAGE = 65536
DEFAULT_SOCKET = "/run/small-item-classifier/control.sock"
DEFAULT_STATE = "/run/small-item-classifier/operational-state.json"
DEFAULT_PREVIEW = "/run/small-item-classifier/remote-preview.jpg"


def publish_state(path, state):
    """Write an atomic, reader-safe, group-readable status snapshot."""
    path = Path(path)
    temp = path.with_name(f".{path.name}.{os.getpid()}")
    try:
        data = json.dumps(state, separators=(",", ":"), allow_nan=False).encode("utf-8")
        temp.write_bytes(data)
        temp.chmod(0o640)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


class ControlServer:
    def __init__(self, path):
        self.path = Path(path)
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            self.path.unlink(missing_ok=True)
            self.sock.bind(str(self.path))
            self.path.chmod(0o660)
            self.sock.listen(4)
            self.sock.setblocking(False)
        except BaseException:
            self.sock.close()
            raise

    def poll(self, handler):
        """Handle at most one local request per runtime iteration."""
        try:
            conn, _ = self.sock.accept()
        except BlockingIOError:
            return
        with conn:
            conn.settimeout(0.2)
            try:
                data = bytearray()
                deadline = time.monotonic() + 0.2
                while b"\n" not in data and len(data) <= MAX_MESSAGE:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("control request receive deadline exceeded")
                    conn.settimeout(remaining)
                    chunk = conn.recv(min(4096, MAX_MESSAGE + 1 - len(data)))
                    if not chunk:
                        break
                    data.extend(chunk)
                if len(data) > MAX_MESSAGE or b"\n" not in data:
                    raise ValueError("control request too large or missing newline")
                request = json.loads(bytes(data).split(b"\n", 1)[0])
                if not isinstance(request, dict):
                    raise ValueError("expected JSON object")
                response = handler(request)
            except Exception as exc:
                response = {"ok": False, "error": str(exc)[:240]}
            try:
                payload = (json.dumps(response, separators=(",", ":"), allow_nan=False) + "\n").encode()
                if len(payload) > MAX_MESSAGE:
                    raise ValueError("control response exceeds 64 KiB")
            except (ValueError, TypeError):
                payload = b'{"ok":false,"error":"invalid or oversized control response"}\n'
            try:
                conn.settimeout(0.2)
                conn.sendall(payload)
            except OSError:
                pass

    def close(self):
        self.sock.close()
        self.path.unlink(missing_ok=True)


def request_control(message, path=DEFAULT_SOCKET, timeout=3.0):
    data = (json.dumps(message, separators=(",", ":"), allow_nan=False) + "\n").encode()
    if len(data) > MAX_MESSAGE:
        raise ValueError("profile payload exceeds 64 KiB")
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(timeout)
        conn.connect(str(path))
        conn.sendall(data)
        answer = bytearray()
        while b"\n" not in answer and len(answer) < MAX_MESSAGE:
            chunk = conn.recv(4096)
            if not chunk:
                break
            answer.extend(chunk)
    if b"\n" not in answer or len(answer) > MAX_MESSAGE:
        raise OSError("invalid classifier control response")
    result = json.loads(bytes(answer).split(b"\n", 1)[0])
    if not isinstance(result, dict) or type(result.get("ok")) is not bool:
        raise ValueError("malformed classifier control response")
    return result

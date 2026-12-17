"""Experimental OpenAI-compatible image classifier; opt-in remote image transfer."""
import base64
import json
import os
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen
import cv2
from .types import Result


class RemoteVLMClassifier:
    def __init__(self, config: dict):
        settings = config.get("vlm", {})
        if settings.get("enabled") is not True:
            raise ValueError("remote VLM disabled; explicitly set classifier.vlm.enabled")
        self.url = settings.get("url", "")
        parsed = urlparse(self.url)
        if parsed.scheme != "https" and not (
            parsed.scheme == "http" and parsed.hostname in ("localhost", "127.0.0.1")
        ):
            raise ValueError("VLM endpoint must be HTTPS or local loopback")
        self.model = settings["model"]
        self.timeout = min(15.0, max(0.1, float(settings.get("timeout_s", 3.0))))
        self.classes = config["classes"]

    def classify(self, rgb) -> Result:
        start = time.perf_counter()
        # Hard limit image size; remote inference is not a deterministic control path.
        h, w = rgb.shape[:2]
        scale = min(1.0, 512 / max(h, w))
        if scale != 1:
            rgb = cv2.resize(rgb, (round(w * scale), round(h * scale)))
        ok, jpeg = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
        if not ok:
            raise ValueError("JPEG encoding failed")
        names = [c["label"] for c in self.classes]
        payload = {
            "model": self.model,
            "messages": [{"role": "user", "content": [
                {"type": "text", "text":
                    "Classify the single object. Respond with EXACTLY one label from: "
                    + ", ".join(names) + ". Reply UNKNOWN if ambiguous."},
                {"type": "image_url", "image_url": {
                    "url": "data:image/jpeg;base64," +
                           base64.b64encode(jpeg).decode("ascii")}},
            ]}],
            "max_tokens": 24,
        }
        token = os.getenv("SIC_VLM_API_KEY", "")
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = "Bearer " + token
        request = Request(self.url, data=json.dumps(payload).encode(),
                          headers=headers, method="POST")
        with urlopen(request, timeout=self.timeout) as response:
            body = json.loads(response.read(32768))
        label = str(body["choices"][0]["message"]["content"]).strip().strip(".").lower()
        matched = next((c for c in self.classes if c["label"].lower() == label), None)
        elapsed = (time.perf_counter() - start) * 1000
        if not matched:
            return Result(0, "UNKNOWN", 0.0, elapsed)
        # Score is zero: remote language responses are not calibrated confidence.
        return Result(matched["id"], matched["label"], 0.0, elapsed,
                      {"uncalibrated": True})

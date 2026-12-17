import json
from pathlib import Path
import threading
import time
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from http.server import HTTPServer

import pytest

from small_item_classifier.android_dev import DevAPI, bounded_read, immutable_write, safe_path
from small_item_classifier.android_gateway import handler


@pytest.fixture
def api(tmp_path):
    runtime = tmp_path / "run"
    datasets = tmp_path / "datasets"
    runtime.mkdir()
    datasets.mkdir()
    return DevAPI(runtime, tmp_path / "dev", datasets)


def test_fixture_without_running_classifier(api):
    data, _ = api.get("/v1/dev/fixture")
    assert data["synthetic"] and len(data["sort_history"]) == 24
    image, kind = api.get(data["sort_history"][0]["image_url"])
    assert kind == "image/jpeg" and image.startswith(b"\xff\xd8")
    assert api.health()["runtime"]["ready"] is False


def test_bounded_dataset_access(api, tmp_path):
    p = api.datasets / "sample.jpg"
    p.write_bytes(b"test")
    assert api.get("/v1/dev/file?root=datasets&path=sample.jpg")[0] == b"test"
    with pytest.raises(ValueError):
        api.get("/v1/dev/file?root=datasets&path=..%2Fsecret.json")
    outside = tmp_path / "secret.json"
    outside.write_text("secret")
    (api.datasets / "link.json").symlink_to(outside)
    with pytest.raises(ValueError):
        safe_path(api.datasets, "link.json")
    with pytest.raises(ValueError):
        bounded_read(p, 2)
    assert [r["name"] for r in api.get("/v1/dev/datasets")[0]["entries"]] == ["sample.jpg"]


def test_immutable_model_staging(api):
    msg = {"model": {"format": "sic-classical-v1", "parameters": {}}}
    result = api.post("/v1/dev/upload-model", msg)
    assert not result["applied"] and not result["validated_for_inference"]
    assert api.post("/v1/dev/upload-model", msg)["sha256"] == result["sha256"]
    assert Path(result["path"]).is_file()
    with pytest.raises(FileExistsError):
        immutable_write(api.models, Path(result["path"]).name, b"different")
    with pytest.raises(ValueError):
        api.post("/v1/dev/upload-model", {"model": {"format": "pickle"}})


def test_timing_and_stale_health(api):
    state = {"ready": True, "timestamp": time.time()-10, "boot_id": "a",
             "sort_history": [{"class_id": 0, "inference_ms": 3, "response_ms": 6},
                              {"class_id": 1, "inference_ms": 5, "response_ms": 10}]}
    (api.runtime / "operational-state.json").write_text(json.dumps(state))
    assert not api.health()["runtime"]["ready"]
    result, _ = api.get("/v1/dev/timing")
    assert result["rejects"] == 1 and result["timing"]["inference_ms"]["mean"] == 4


@pytest.mark.parametrize("enabled", [False, True])
def test_authenticated_capability_and_dev_opt_in(api, enabled):
    token = "a"*32
    server = HTTPServer(("127.0.0.1", 0), handler(api.runtime, token, "127.0.0.1",
                                                  api if enabled else None))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = "http://127.0.0.1:" + str(server.server_port)
    def get(path, auth=True):
        req = Request(base+path, headers={"Authorization": "Bearer "+token} if auth else {})
        with urlopen(req, timeout=3) as r:
            return json.load(r)
    try:
        with pytest.raises(HTTPError) as err:
            get("/v1/capabilities", False)
        assert err.value.code == 403
        assert get("/v1/capabilities")["development_api"] == enabled
        if enabled:
            assert get("/v1/dev/fixture")["synthetic"]
        else:
            with pytest.raises(HTTPError) as err:
                get("/v1/dev/fixture")
            assert err.value.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)

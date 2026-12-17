"""GUI-exported files and runtime startup share the same profile decoder."""
from small_item_classifier.config import load_config
from small_item_classifier.operational_profile import export_profile, import_profile, load_document
from small_item_classifier.profile_document import read_profile, save_profile_document


def test_toml_profile_roundtrip_for_runtime(tmp_path):
    cfg = load_config()
    document = export_profile(cfg, name="Round trip")
    path = tmp_path / "sorting.toml"
    save_profile_document(path, document)
    assert load_document(path) == document
    assert read_profile(path, cfg) == document
    assert import_profile(load_document(path), cfg) == (cfg, None, "Round trip")

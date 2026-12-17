"""Regression coverage for cold and live profile validation."""
from copy import deepcopy

import pytest

from small_item_classifier.config import load_config
from small_item_classifier.injectable import InjectionController
from small_item_classifier.operational_profile import export_profile, import_profile, validate_hot_swap


@pytest.mark.parametrize("edit", [
    lambda c: c.update(classifier=[]),
    lambda c: c["classifier"].update(classes=[]),
    lambda c: c["classifier"]["classes"][0].update(id=True),
    lambda c: c["classifier"]["classes"][0].update(label=""),
    lambda c: c["classifier"]["classes"][0].pop("hue"),
    lambda c: c["classifier"].update(backend="unsupported"),
    lambda c: c["classifier"].update(min_saturation=256),
    lambda c: c["classifier"].update(min_concentration=float("nan")),
    lambda c: c.update(roi=[0, 0, 0, 20]),
])
def test_invalid_profile_rejected_on_import_and_live_apply(edit):
    baseline = load_config()
    candidate = deepcopy(baseline)
    edit(candidate)
    with pytest.raises(ValueError):
        import_profile(export_profile(candidate), baseline)
    with pytest.raises(ValueError):
        validate_hot_swap(baseline, candidate)
    assert baseline == load_config()


@pytest.mark.parametrize("edit", [
    lambda c: c["serial"].update(protocol="invalid"),
    lambda c: c["serial"].update(baud=0),
    lambda c: c["camera"].update(width=0),
])
def test_invalid_hardware_in_cold_profile_rejected(edit):
    baseline = load_config()
    candidate = deepcopy(baseline)
    edit(candidate)
    with pytest.raises(ValueError):
        import_profile(export_profile(candidate), baseline)


def test_class_update_preflight_does_not_mutate_injection_mapping():
    controller = InjectionController([1, 2])
    candidate = [{"id": 3}]
    assert controller.check_class_update(candidate) == {0, 3}
    assert controller.valid_ids == {0, 1, 2}
    controller.update_classes(candidate)
    assert controller.valid_ids == {0, 3}

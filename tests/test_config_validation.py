"""Tests for bbox validation and whole-catalog checks in config.py."""

import pytest

import config


@pytest.mark.parametrize(
    "bbox, msg",
    [
        ([16.45, 16.57, 80.56, 80.70], "must be a mapping"),
        ({**config.DEFAULT_BBOX, "min_lat": "abc"}, "min_lat must be a number"),
        ({**config.DEFAULT_BBOX, "max_lon": None}, "max_lon must be a number"),
        ({**config.DEFAULT_BBOX, "min_lon": True}, "min_lon must be a number"),
        ({**config.DEFAULT_BBOX, "max_lat": float("nan")}, "max_lat must be finite"),
    ],
)
def test_validate_bbox_names_the_bad_value(bbox, msg):
    with pytest.raises(ValueError, match=msg):
        config.validate_bbox(bbox)


def test_validate_bbox_accepts_numeric_strings():
    bbox = {k: str(v) for k, v in config.DEFAULT_BBOX.items()}
    assert config.validate_bbox(bbox) == config.DEFAULT_BBOX

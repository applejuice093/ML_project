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


def test_catalog_problems_is_empty_for_the_shipped_catalog():
    assert config.catalog_problems(config.load_storm_catalog()) == []


def test_catalog_problems_reports_every_issue():
    good = {"id": "a", "start_date": "2024-01-01", "end_date": "2024-01-02"}
    catalog = {
        "study_area": {"bbox": {**config.DEFAULT_BBOX, "min_lat": 99}},
        "storms": [
            good,
            dict(good),
            "not-a-storm",
            {"id": "b", "start_date": "2024-02-02", "end_date": "2024-02-01"},
        ],
    }
    problems = config.catalog_problems(catalog)
    assert len(problems) == 4
    assert problems[0].startswith("study_area.bbox")
    assert "duplicate id 'a'" in problems[1]
    assert "expected a mapping" in problems[2]
    assert "storms[3]" in problems[3]


def test_load_storm_catalog_reports_yaml_errors_with_path(tmp_path):
    bad = tmp_path / "storm_catalog.yaml"
    bad.write_text("storms:\n  - id: x\n\tname: tab-indented\n", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid YAML") as exc:
        config.load_storm_catalog(bad)
    assert str(bad) in str(exc.value)


def test_load_storm_catalog_rejects_non_mapping(tmp_path):
    bad = tmp_path / "storm_catalog.yaml"
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must be a mapping"):
        config.load_storm_catalog(bad)

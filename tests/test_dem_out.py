"""Tests for the --out location check in download_dem.py."""

from pathlib import Path

from download_dem import dem_out_warning


def test_default_style_path_needs_no_warning(tmp_path: Path):
    assert dem_out_warning(tmp_path / "cop30.tif", tmp_path) is None
    assert dem_out_warning(tmp_path / "COP30.TIFF", tmp_path) is None


def test_wrong_suffix_is_explained(tmp_path: Path):
    msg = dem_out_warning(tmp_path / "cop30.img", tmp_path)
    assert msg is not None and ".tif/.tiff" in msg and "--dem" in msg


def test_other_directory_is_explained(tmp_path: Path):
    other = tmp_path / "elsewhere"
    msg = dem_out_warning(other / "cop30.tif", tmp_path)
    assert msg is not None and "not directly inside" in msg

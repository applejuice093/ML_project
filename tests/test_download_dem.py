"""Tests for DEM download helpers (no network, no API key)."""

import pytest

from download_dem import is_tiff, redact, stream_to_file


def test_stream_to_file_writes_and_counts(tmp_path):
    out = tmp_path / "dem" / "bbox.tif"
    assert stream_to_file([b"ab", b"", b"cde"], out) == 5
    assert out.read_bytes() == b"abcde"
    assert not (tmp_path / "dem" / "bbox.tif.part").exists()


def test_stream_to_file_leaves_nothing_on_interrupt(tmp_path):
    out = tmp_path / "bbox.tif"

    def broken():
        yield b"partial"
        raise OSError("connection reset")

    with pytest.raises(OSError):
        stream_to_file(broken(), out)
    assert list(tmp_path.iterdir()) == []


def test_redact_hides_api_key():
    msg = "GET https://portal.opentopography.org/API/globaldem?API_Key=abc123 failed"
    assert "abc123" not in redact(msg, "abc123")
    assert redact("no key here", "") == "no key here"


def test_is_tiff_checks_magic_bytes(tmp_path):
    good = tmp_path / "le.tif"
    good.write_bytes(b"II*\x00rest")
    big = tmp_path / "be.tif"
    big.write_bytes(b"MM\x00*rest")
    html = tmp_path / "err.tif"
    html.write_bytes(b"<html>Invalid API key</html>")
    assert is_tiff(good) and is_tiff(big)
    assert not is_tiff(html)
    assert not is_tiff(tmp_path / "missing.tif")

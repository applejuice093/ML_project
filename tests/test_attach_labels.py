"""Tests for flood-label discovery helpers (no rasterio required)."""

from pathlib import Path

from attach_labels import (
    list_flood_rasters,
    list_flood_vectors,
    pick_flood_source,
    vector_intersect_flood_flags,
)


def test_list_flood_rasters_finds_tif_and_tiff(tmp_path: Path):
    (tmp_path / "a.tif").write_bytes(b"x")
    (tmp_path / "b.tiff").write_bytes(b"x")
    (tmp_path / "skip.txt").write_text("nope")
    names = [p.name for p in list_flood_rasters(tmp_path)]
    assert names == ["a.tif", "b.tiff"]


def test_list_flood_vectors_finds_geojson_gpkg_shp(tmp_path: Path):
    for name in ("flood.geojson", "flood.gpkg", "flood.shp", "noise.csv"):
        (tmp_path / name).write_bytes(b"x")
    names = [p.name for p in list_flood_vectors(tmp_path)]
    assert names == ["flood.geojson", "flood.gpkg", "flood.shp"]


def test_list_helpers_empty_dir(tmp_path: Path):
    assert list_flood_rasters(tmp_path) == []
    assert list_flood_vectors(tmp_path) == []


def test_pick_flood_source_prefers_raster_and_warns(tmp_path: Path, capsys):
    for name in ("b.tif", "a.tif", "flood.geojson"):
        (tmp_path / name).write_bytes(b"x")
    method, path = pick_flood_source(tmp_path)
    assert method == "raster_sample"
    assert path.name == "a.tif"
    err = capsys.readouterr().err
    assert "b.tif" in err and "flood.geojson" in err


def test_pick_flood_source_vector_only_no_warning(tmp_path: Path, capsys):
    (tmp_path / "flood.gpkg").write_bytes(b"x")
    assert pick_flood_source(tmp_path) == ("vector_intersects", tmp_path / "flood.gpkg")
    assert capsys.readouterr().err == ""


def test_pick_flood_source_empty(tmp_path: Path):
    assert pick_flood_source(tmp_path) is None


def test_list_flood_vectors_accepts_json_but_not_meta_json(tmp_path: Path):
    # ingest_flood_extents.py accepts .json and writes ingest.meta.json next to it.
    (tmp_path / "flood.json").write_text("{}")
    (tmp_path / "ingest.meta.json").write_text("{}")
    assert [p.name for p in list_flood_vectors(tmp_path)] == ["flood.json"]


def test_list_flood_rasters_is_case_insensitive(tmp_path: Path):
    (tmp_path / "FLOOD.TIF").write_bytes(b"x")
    assert [p.name for p in list_flood_rasters(tmp_path)] == ["FLOOD.TIF"]


def test_list_helpers_missing_dir(tmp_path: Path):
    assert list_flood_rasters(tmp_path / "nope") == []


def _nodes(crs="EPSG:4326"):
    import geopandas as gpd
    from shapely.geometry import Point

    return gpd.GeoDataFrame(
        geometry=[Point(80.60, 16.50), Point(80.68, 16.56)], crs=crs
    )


def _write_flood(path: Path, crs):
    import geopandas as gpd
    from shapely.geometry import box

    gdf = gpd.GeoDataFrame(geometry=[box(80.59, 16.49, 80.61, 16.51)], crs="EPSG:4326")
    if crs is not None:
        gdf = gdf.to_crs(crs)
    gdf.to_file(path, driver="GeoJSON")


def test_vector_flags_reproject_projected_flood_layer(tmp_path: Path):
    path = tmp_path / "flood.geojson"
    _write_flood(path, "EPSG:32644")
    assert vector_intersect_flood_flags(_nodes(), path) == [True, False]


def test_vector_flags_handle_nodes_without_crs(tmp_path: Path):
    path = tmp_path / "flood.geojson"
    _write_flood(path, None)
    assert vector_intersect_flood_flags(_nodes(crs=None), path) == [True, False]

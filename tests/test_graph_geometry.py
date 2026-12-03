"""Tests for how build_drain_graph handles unusual waterway geometries."""

import pytest

gpd = pytest.importorskip("geopandas")
from shapely.geometry import (  # noqa: E402
    GeometryCollection,
    LineString,
    Point,
    Polygon,
)

from build_drain_graph import graph_from_lines  # noqa: E402


def test_graph_skips_point_and_polygon_waterways():
    gdf = gpd.GeoDataFrame(
        {"waterway": ["drain", "pond", "spring", "mixed"]},
        geometry=[
            LineString([(80.60, 16.50), (80.61, 16.50)]),
            Polygon([(80.62, 16.50), (80.63, 16.50), (80.63, 16.51)]),
            Point(80.64, 16.50),
            GeometryCollection(
                [Point(80.65, 16.5), LineString([(80.61, 16.50), (80.61, 16.52)])]
            ),
        ],
        crs="EPSG:4326",
    )
    G = graph_from_lines(gdf)
    # Only the two line segments become edges; they share (80.61, 16.50).
    assert G.number_of_edges() == 2
    assert G.number_of_nodes() == 3

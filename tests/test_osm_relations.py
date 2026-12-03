"""Tests for waterway relations and gaps in Overpass way geometry."""

from fetch_osm_drains import (
    elements_to_geojson,
    split_at_missing_nodes,
    waterway_relation_member_tags,
)

NODES = [
    {"type": "node", "id": 1, "lon": 80.60, "lat": 16.50},
    {"type": "node", "id": 2, "lon": 80.61, "lat": 16.51},
    {"type": "node", "id": 3, "lon": 80.62, "lat": 16.52},
]


def _relation(rel_id, tags, *way_ids):
    return {
        "type": "relation",
        "id": rel_id,
        "tags": tags,
        "members": [{"type": "way", "ref": w, "role": ""} for w in way_ids],
    }


def test_untagged_members_of_waterway_relation_are_kept():
    data = {
        "elements": NODES
        + [
            _relation(
                500, {"type": "waterway", "waterway": "canal", "name": "Budameru"}, 30
            ),
            {"type": "way", "id": 30, "nodes": [1, 2, 3]},
        ]
    }
    (feat,) = elements_to_geojson(data)["features"]
    props = feat["properties"]
    assert props["osm_id"] == 30
    assert props["waterway"] == "canal"
    assert props["name"] == "Budameru"
    assert props["osm_relation_id"] == 500


def test_own_way_tags_win_over_relation_tags():
    data = {
        "elements": NODES
        + [
            _relation(500, {"type": "waterway", "waterway": "river"}, 31),
            {"type": "way", "id": 31, "nodes": [1, 2], "tags": {"waterway": "drain"}},
        ]
    }
    (feat,) = elements_to_geojson(data)["features"]
    assert feat["properties"]["waterway"] == "drain"
    assert "osm_relation_id" not in feat["properties"]


def test_multipolygon_riverbank_members_are_not_drains():
    data = {
        "elements": NODES
        + [
            _relation(600, {"type": "multipolygon", "waterway": "riverbank"}, 32),
            {"type": "way", "id": 32, "nodes": [1, 2, 3]},
        ]
    }
    assert elements_to_geojson(data)["features"] == []


def test_lowest_relation_id_wins_for_shared_members():
    data = {
        "elements": [
            _relation(9, {"type": "waterway", "waterway": "river", "name": "B"}, 7),
            _relation(3, {"type": "waterway", "waterway": "canal", "name": "A"}, 7),
        ]
    }
    assert waterway_relation_member_tags(data)[7] == {
        "waterway": "canal",
        "name": "A",
        "osm_relation_id": 3,
    }


def test_way_with_missing_node_is_split_not_bridged():
    nodes = NODES + [{"type": "node", "id": 4, "lon": 80.63, "lat": 16.53}]
    data = {
        "elements": nodes
        + [{"type": "way", "id": 40, "nodes": [1, 2, 99, 3, 4], "tags": {"waterway": "drain"}}]
    }
    (feat,) = elements_to_geojson(data)["features"]
    assert feat["geometry"] == {
        "type": "MultiLineString",
        "coordinates": [[[80.60, 16.50], [80.61, 16.51]], [[80.62, 16.52], [80.63, 16.53]]],
    }


def test_split_at_missing_nodes_drops_single_point_runs():
    coords = {n["id"]: (n["lon"], n["lat"]) for n in NODES}
    assert split_at_missing_nodes([1, 99, 2, 3], coords) == [
        [[80.61, 16.51], [80.62, 16.52]]
    ]
    assert split_at_missing_nodes([1, 99, 2], coords) == []
    assert split_at_missing_nodes([], coords) == []


def test_osm_tags_cannot_overwrite_the_way_id():
    data = {
        "elements": NODES
        + [
            {
                "type": "way",
                "id": 50,
                "nodes": [1, 2],
                "tags": {"waterway": "drain", "osm_id": "bogus", "osm_type": "node"},
            }
        ]
    }
    (feat,) = elements_to_geojson(data)["features"]
    assert feat["properties"]["osm_id"] == 50
    assert feat["properties"]["osm_type"] == "way"

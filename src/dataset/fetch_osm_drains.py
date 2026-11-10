"""Fetch OSM waterway / drain / canal features via Overpass for the study bbox."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from config import (
    RAW_DIR,
    bbox_overpass,
    ensure_dirs,
    get_bbox,
    load_storm_catalog,
)

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://lz4.overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]

HEADERS = {
    "User-Agent": "DrainSenseML/0.1 (dataset build; research; contact: local)",
    "Accept": "application/json",
}


def build_query(bbox_str: str) -> str:
    # waterway=* covers river, stream, canal, drain, ditch, etc.
    return f"""
[out:json][timeout:180];
(
  way["waterway"]({bbox_str});
  relation["waterway"]({bbox_str});
);
out body;
>;
out skel qt;
""".strip()


def overpass_runtime_error(data: dict) -> str | None:
    """Return Overpass's runtime-error remark, or None for a complete result.

    When a query times out or runs out of memory, Overpass still answers
    HTTP 200 with whatever elements it had, plus a ``remark`` such as
    "runtime error: Query timed out ...". That partial result must not be
    treated as the full waterway network.
    """
    remark = data.get("remark") or ""
    return remark if "runtime error" in remark.lower() else None


def overpass_fetch(query: str, timeout: int = 200, retry_delay_s: float = 5.0) -> dict:
    """POST the query to each mirror in turn; return the first JSON response."""
    last_err: Exception | None = None
    for url in OVERPASS_URLS:
        try:
            r = requests.post(
                url,
                data={"data": query},
                headers=HEADERS,
                timeout=timeout,
            )
            r.raise_for_status()
            data = r.json()
            err = overpass_runtime_error(data)
            if err:
                raise RuntimeError(f"partial Overpass result: {err}")
            return data
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"Overpass failed at {url}: {e}", file=sys.stderr)
            if url != OVERPASS_URLS[-1]:
                time.sleep(retry_delay_s)
    raise RuntimeError(f"All Overpass endpoints failed: {last_err}")


def elements_to_geojson(data: dict) -> dict:
    """Minimal OSM JSON → GeoJSON (LineStrings for ways).

    The ``>;`` recursion in the query returns member ways of relations a second
    time (as untagged ``skel`` copies), so ways are de-duplicated by id and the
    tagged copy wins.
    """
    nodes = {
        el["id"]: (el["lon"], el["lat"])
        for el in data.get("elements", [])
        if el.get("type") == "node" and "lon" in el and "lat" in el
    }
    ways: dict[int, dict] = {}
    for el in data.get("elements", []):
        if el.get("type") != "way":
            continue
        prev = ways.get(el["id"])
        if prev is None or (not prev.get("tags") and el.get("tags")):
            ways[el["id"]] = el
    features = []
    for el in ways.values():
        tags = el.get("tags", {}) or {}
        # Skeleton copies from relation recursion can win when no tagged
        # duplicate exists; they have no waterway=* and are not drains.
        if "waterway" not in tags:
            continue
        coords = []
        for nid in el.get("nodes", []):
            if nid in nodes:
                coords.append(list(nodes[nid]))
        if len(coords) < 2:
            continue
        features.append(
            {
                "type": "Feature",
                "geometry": {"type": "LineString", "coordinates": coords},
                "properties": {
                    "osm_id": el["id"],
                    "osm_type": "way",
                    **tags,
                },
            }
        )
    return {
        "type": "FeatureCollection",
        "features": features,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch OSM drains/waterways")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output GeoJSON path",
    )
    args = parser.parse_args()
    ensure_dirs()
    catalog = load_storm_catalog()
    bbox = get_bbox(catalog)
    bbox_str = bbox_overpass(bbox)
    out = args.out or (RAW_DIR / "osm" / "waterways_vijayawada_bbox.geojson")

    print(f"Bbox (S,W,N,E): {bbox_str}")
    query = build_query(bbox_str)
    try:
        data = overpass_fetch(query)
    except RuntimeError as e:
        raise SystemExit(f"{e}\nTry again later; existing GeoJSON was left untouched.") from e
    n_el = len(data.get("elements", []))
    print(f"Overpass elements: {n_el}")

    gj = elements_to_geojson(data)
    n_feat = len(gj["features"])
    if n_feat == 0:
        raise SystemExit(
            f"Overpass returned no waterway LineStrings for {bbox_str}; "
            "not overwriting the existing GeoJSON."
        )
    meta = {
        "fetched_at_utc": datetime.now(timezone.utc).isoformat(),
        "bbox": bbox,
        "overpass_element_count": n_el,
        "feature_count": n_feat,
        "query_note": "way/relation waterway=* in study bbox",
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as f:
        json.dump(gj, f)
    meta_path = out.with_suffix(".meta.json")
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"Wrote {n_feat} features → {out}")
    print(f"Meta → {meta_path}")


if __name__ == "__main__":
    # Allow running as script from src/dataset or via python -m
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

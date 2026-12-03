"""Attach observed flood-extent labels to drain-graph nodes/edges.

Requires ingest_flood_extents.py output. Does NOT create SCS-CN synthetic labels.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from config import (
    INTERIM_DIR,
    PROCESSED_DIR,
    ensure_dirs,
    require_storm,
    validate_version,
)


RASTER_SUFFIXES = (".tif", ".tiff")
# Must match what ingest_flood_extents.py accepts, or an ingested .json
# product is silently skipped here.
VECTOR_SUFFIXES = (".geojson", ".json", ".gpkg", ".shp")


def _list_by_suffix(flood_dir: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """Files in ``flood_dir`` whose suffix (any case) is in ``suffixes``.

    Results are grouped in ``suffixes`` order and sorted by name inside each
    group. Pipeline metadata such as ``ingest.meta.json`` is never a flood
    product and is skipped.
    """
    if not flood_dir.is_dir():
        return []
    files = [
        p
        for p in flood_dir.iterdir()
        if p.is_file() and not p.name.lower().endswith(".meta.json")
    ]
    out: list[Path] = []
    for suf in suffixes:
        out += sorted(p for p in files if p.suffix.lower() == suf)
    return out


def list_flood_rasters(flood_dir: Path) -> list[Path]:
    return _list_by_suffix(flood_dir, RASTER_SUFFIXES)


def list_flood_vectors(flood_dir: Path) -> list[Path]:
    return _list_by_suffix(flood_dir, VECTOR_SUFFIXES)


def pick_flood_source(flood_dir: Path) -> tuple[str, Path] | None:
    """Choose the flood product to label from: ``(method, path)`` or None.

    Rasters win over vectors. If several candidates exist only the first (by
    name) is used, so warn instead of silently ignoring the rest.
    """
    rasters = list_flood_rasters(flood_dir)
    vectors = list_flood_vectors(flood_dir)
    if rasters:
        method, cands = "raster_sample", rasters
    elif vectors:
        method, cands = "vector_intersects", vectors
    else:
        return None
    others = [p.name for p in (rasters + vectors) if p != cands[0]]
    if others:
        print(
            f"Warning: using {cands[0].name}; ignoring {others}. "
            "Keep one product per storm in the interim folder.",
            file=sys.stderr,
        )
    return method, cands[0]


def sample_raster_flood_flags(nodes, raster_path: Path) -> list[bool]:
    """Sample a flood raster at each node; True where pixel value > 0."""
    import rasterio

    flooded: list[bool] = []
    with rasterio.open(raster_path) as src:
        pts = nodes
        if src.crs is not None and nodes.crs is not None:
            pts = nodes.to_crs(src.crs)
        nodata = src.nodata
        coords = [(g.x, g.y) for g in pts.geometry]
        for val in src.sample(coords):
            try:
                v = val[0]
                is_flood = (
                    v is not None
                    and not (nodata is not None and v == nodata)
                    and float(v) > 0
                )
            except Exception:  # noqa: BLE001
                is_flood = False
            flooded.append(bool(is_flood))
    return flooded


def vector_intersect_flood_flags(nodes, vector_path: Path) -> list[bool]:
    """Mark nodes that intersect the flood vector layer."""
    import geopandas as gpd

    flood = gpd.read_file(vector_path)
    if nodes.crs is None:
        # nodes.geojson is written in lon/lat (see build_drain_graph.export_geojson).
        nodes = nodes.set_crs("EPSG:4326")
    if flood.crs is None:
        print(
            f"Warning: {vector_path.name} has no CRS; assuming {nodes.crs}",
            file=sys.stderr,
        )
        flood = flood.set_crs(nodes.crs)
    else:
        flood = flood.to_crs(nodes.crs)
    # GeoPandas >= 1.0 deprecates unary_union in favour of union_all().
    union = flood.union_all() if hasattr(flood, "union_all") else flood.unary_union
    return [bool(geom.intersects(union)) for geom in nodes.geometry]


def main() -> None:
    parser = argparse.ArgumentParser(description="Attach observed flood labels to graph")
    parser.add_argument("--storm-id", default="budameru_2024_sep")
    parser.add_argument("--graph-version", default="v1")
    parser.add_argument(
        "--flood-dir",
        type=Path,
        default=None,
        help="Interim flood_extents/<storm_id> directory",
    )
    args = parser.parse_args()
    try:
        validate_version(args.graph_version)
    except ValueError as e:
        raise SystemExit(f"Bad --graph-version: {e}") from e
    ensure_dirs()
    require_storm(args.storm_id)

    flood_dir = args.flood_dir or (
        INTERIM_DIR / "flood_extents" / args.storm_id
    )
    graph_dir = PROCESSED_DIR / "drain_graph" / args.graph_version
    nodes_path = graph_dir / "nodes.geojson"

    if not flood_dir.exists():
        print(
            f"No ingested flood extents at {flood_dir}.\n"
            "1) Obtain NRSC/Sentinel-1/IFI product (see ingest_flood_extents.py --checklist)\n"
            "2) python src/dataset/ingest_flood_extents.py --storm-id "
            f"{args.storm_id} --input <path>\n"
            "3) Re-run this script.\n"
            "Do NOT use SCS-CN synthetic flood maps as ground truth.",
            file=sys.stderr,
        )
        sys.exit(2)

    if not nodes_path.exists():
        print(
            f"Graph nodes missing: {nodes_path}. Run build_drain_graph.py first.",
            file=sys.stderr,
        )
        sys.exit(1)

    try:
        import geopandas as gpd
    except ImportError as e:
        print(f"Missing dependency: {e}", file=sys.stderr)
        sys.exit(1)

    nodes = gpd.read_file(nodes_path)
    picked = pick_flood_source(flood_dir)
    if picked is None:
        print(
            f"No flood product ({', '.join(RASTER_SUFFIXES + VECTOR_SUFFIXES)}) "
            f"in {flood_dir}",
            file=sys.stderr,
        )
        sys.exit(1)
    method, source = picked
    if method == "raster_sample":
        try:
            flooded = sample_raster_flood_flags(nodes, source)
        except ImportError as e:
            print(f"Missing dependency: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        flooded = vector_intersect_flood_flags(nodes, source)
    source_file = str(source)

    nodes = nodes.copy()
    nodes["flooded"] = flooded
    nodes["label_source"] = "observed_flood_extent"
    nodes["storm_id"] = args.storm_id

    out_dir = PROCESSED_DIR / "labeled" / args.storm_id / args.graph_version
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "nodes_labeled.geojson"
    nodes.to_file(out_path, driver="GeoJSON")
    meta = {
        "labeled_at_utc": datetime.now(timezone.utc).isoformat(),
        "storm_id": args.storm_id,
        "graph_version": args.graph_version,
        "method": method,
        "source_file": source_file,
        "n_nodes": len(nodes),
        "n_flooded": int(sum(flooded)),
        "synthetic_scs_cn": False,
    }
    with open(out_dir / "labels.meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"Labeled {meta['n_flooded']}/{meta['n_nodes']} nodes flooded → {out_path}")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

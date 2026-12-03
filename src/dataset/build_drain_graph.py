"""Build a versioned drain/canal graph from OSM waterways (+ optional DEM attributes).

Phase 1: topology from OSM GeoJSON; node elevation from DEM when available.
Outputs GraphML + node/edge GeoJSON under data/interim/ and data/processed/.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import networkx as nx

from config import INTERIM_DIR, PROCESSED_DIR, RAW_DIR, ensure_dirs, validate_version

try:
    import geopandas as gpd
    from shapely.geometry import LineString
except ImportError:  # pragma: no cover
    gpd = None  # type: ignore
    LineString = None  # type: ignore


EARTH_RADIUS_M = 6_371_008.8


def haversine_m(lon1: float, lat1: float, lon2: float, lat2: float) -> float:
    """Great-circle distance in metres between two lon/lat points (WGS84 sphere)."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = phi2 - phi1
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def load_waterways(path: Path):
    if gpd is None:
        raise SystemExit("geopandas required: pip install -r requirements-dataset.txt")
    return gpd.read_file(path)


def graph_from_lines(gdf) -> nx.Graph:
    """Split every (Multi)LineString into consecutive segments.

    Nodes are vertex coordinates rounded to 6 decimals (~0.1 m), so ways that
    share a vertex are joined. Duplicate segments are added once.
    """
    G = nx.Graph()
    for _, row in gdf.iterrows():
        geom = row.geometry
        if geom is None or geom.is_empty:
            continue
        if geom.geom_type == "LineString":
            lines = [geom]
        elif geom.geom_type in ("MultiLineString", "GeometryCollection"):
            lines = list(geom.geoms)
        else:
            # OSM waterways occasionally come back as Points or Polygons
            # (e.g. a mapped pond); they have no ``.geoms`` and used to crash
            # the build with AttributeError. They are not drain segments.
            continue
        props = {k: row[k] for k in gdf.columns if k != "geometry"}
        # JSON-serialize non-primitive props for GraphML later
        clean = {}
        for k, v in props.items():
            if v is None:
                continue
            # geopandas fills missing OSM tags with NaN; drop them so GraphML
            # and GeoJSON exports don't carry meaningless "nan" attributes.
            if isinstance(v, float) and math.isnan(v):
                continue
            if isinstance(v, (str, int, float, bool)):
                clean[k] = v
            else:
                clean[k] = str(v)
        for line in lines:
            if not isinstance(line, LineString) or len(line.coords) < 2:
                continue
            coords = list(line.coords)
            for i in range(len(coords) - 1):
                u = (round(coords[i][0], 6), round(coords[i][1], 6))
                v = (round(coords[i + 1][0], 6), round(coords[i + 1][1], 6))
                # After 6-dp rounding, consecutive vertices can collapse; skip
                # zero-length self-loops so GraphML stays a simple network.
                if u == v:
                    continue
                if u not in G:
                    G.add_node(u, lon=u[0], lat=u[1])
                if v not in G:
                    G.add_node(v, lon=v[0], lat=v[1])
                if G.has_edge(u, v):
                    continue
                length_deg = (
                    (u[0] - v[0]) ** 2 + (u[1] - v[1]) ** 2
                ) ** 0.5
                length_m = haversine_m(u[0], u[1], v[0], v[1])
                G.add_edge(u, v, length_deg=length_deg, length_m=length_m, **clean)
    return G


DEM_SUFFIXES = (".tif", ".tiff")


def find_default_dem(dem_dir: Path) -> Path | None:
    """Return the first GeoTIFF in ``dem_dir`` by name, or None.

    Sorted so repeated builds pick the same file (``glob`` order is
    filesystem-dependent), and case-insensitive so ``DEM.TIF`` from Windows
    tools is found too.
    """
    if not dem_dir.is_dir():
        return None
    cands = sorted(
        p for p in dem_dir.iterdir() if p.is_file() and p.suffix.lower() in DEM_SUFFIXES
    )
    return cands[0] if cands else None


def clean_elevation(value, nodata) -> float | None:
    """Return a DEM sample as float, or None for nodata / NaN / non-numeric.

    Many float DEMs use NaN as nodata, and ``NaN == NaN`` is False, so the
    plain equality check let NaN elevations through.
    """
    if value is None:
        return None
    try:
        z = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(z):
        return None
    if nodata is not None and z == float(nodata):
        return None
    return z


def lonlat_to_crs(
    coords: list[tuple[float, float]], dst_crs
) -> list[tuple[float, float]]:
    """Reproject lon/lat pairs to ``dst_crs`` (anything pyproj accepts).

    Returns ``coords`` unchanged when ``dst_crs`` is None or geographic WGS84.
    """
    if dst_crs is None:
        return coords
    from pyproj import CRS, Transformer

    dst = CRS.from_user_input(dst_crs)
    if dst.equals(CRS.from_epsg(4326), ignore_axis_order=True):
        return coords
    t = Transformer.from_crs("EPSG:4326", dst, always_xy=True)
    return [t.transform(x, y) for x, y in coords]


def attach_dem_elevations(G: nx.Graph, dem_path: Path | None) -> int:
    """Sample DEM at nodes if rasterio + DEM exist. Returns count of nodes with z."""
    if dem_path is None or not dem_path.exists():
        return 0
    try:
        import rasterio
        from rasterio.sample import sample_gen
    except ImportError:
        print("rasterio not installed; skipping DEM elevations", file=sys.stderr)
        return 0
    n = 0
    with rasterio.open(dem_path) as src:
        coords = [(G.nodes[nid]["lon"], G.nodes[nid]["lat"]) for nid in G.nodes]
        # Node coords are EPSG:4326; a projected DEM (e.g. UTM 44N) must be
        # sampled in its own CRS or every lookup misses the raster.
        dem_crs = src.crs.to_wkt() if src.crs is not None else None
        coords = lonlat_to_crs(coords, dem_crs)
        for nid, val in zip(G.nodes, sample_gen(src, coords)):
            z = clean_elevation(val[0] if val is not None and len(val) else None, src.nodata)
            if z is not None:
                G.nodes[nid]["elev_m"] = z
                n += 1
    return n


def graph_component_stats(G: nx.Graph) -> dict[str, int]:
    """Return simple connectivity stats for graph.meta.json."""
    if G.number_of_nodes() == 0:
        return {"n_components": 0, "n_isolated_nodes": 0, "largest_component_nodes": 0}
    components = list(nx.connected_components(G))
    sizes = [len(c) for c in components]
    return {
        "n_components": len(components),
        "n_isolated_nodes": sum(1 for s in sizes if s == 1),
        "largest_component_nodes": max(sizes),
    }


def export_geojson(G: nx.Graph, nodes_path: Path, edges_path: Path) -> None:
    node_features = []
    for nid, data in G.nodes(data=True):
        node_features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "Point",
                    "coordinates": [data["lon"], data["lat"]],
                },
                "properties": {
                    k: v for k, v in data.items() if k not in ("lon", "lat")
                },
            }
        )
    edge_features = []
    for u, v, data in G.edges(data=True):
        edge_features.append(
            {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [
                        [G.nodes[u]["lon"], G.nodes[u]["lat"]],
                        [G.nodes[v]["lon"], G.nodes[v]["lat"]],
                    ],
                },
                "properties": dict(data),
            }
        )
    nodes_path.parent.mkdir(parents=True, exist_ok=True)
    with open(nodes_path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": node_features}, f)
    with open(edges_path, "w", encoding="utf-8") as f:
        json.dump({"type": "FeatureCollection", "features": edge_features}, f)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build drain graph from OSM")
    parser.add_argument(
        "--osm",
        type=Path,
        default=RAW_DIR / "osm" / "waterways_vijayawada_bbox.geojson",
    )
    parser.add_argument(
        "--dem",
        type=Path,
        default=None,
        help="Optional DEM GeoTIFF for node elevations",
    )
    parser.add_argument("--version", default="v1")
    args = parser.parse_args()
    try:
        validate_version(args.version)
    except ValueError as e:
        raise SystemExit(f"Bad --version: {e}") from e
    ensure_dirs()

    if not args.osm.exists():
        print(f"OSM GeoJSON missing: {args.osm}. Run fetch_osm_drains.py first.", file=sys.stderr)
        sys.exit(1)

    gdf = load_waterways(args.osm)
    print(f"Loaded {len(gdf)} waterway features from {args.osm}")
    G = graph_from_lines(gdf)
    if G.number_of_edges() == 0:
        # Writing an empty graph would overwrite a good v1 build with nothing.
        print(
            f"No usable LineStrings in {args.osm} ({len(gdf)} features); "
            "re-run fetch_osm_drains.py. Nothing written.",
            file=sys.stderr,
        )
        sys.exit(1)
    dem_path = args.dem
    if dem_path is None:
        dem_path = find_default_dem(RAW_DIR / "dem")
        if dem_path is not None:
            print(f"Using DEM {dem_path} (pass --dem to choose another)")
    n_z = attach_dem_elevations(G, dem_path)
    stats = graph_component_stats(G)
    print(
        f"Graph: {G.number_of_nodes()} nodes, {G.number_of_edges()} edges; "
        f"elev={n_z}; components={stats['n_components']}"
    )

    out_dir = PROCESSED_DIR / "drain_graph" / args.version
    out_dir.mkdir(parents=True, exist_ok=True)
    graphml = out_dir / "drain_graph.graphml"
    # GraphML needs string node ids
    H = nx.convert_node_labels_to_integers(G, label_attribute="coord")
    for _, d in H.nodes(data=True):
        if "coord" in d:
            d["coord"] = str(d["coord"])
    nx.write_graphml(H, graphml)
    export_geojson(
        G,
        out_dir / "nodes.geojson",
        out_dir / "edges.geojson",
    )
    meta = {
        "built_at_utc": datetime.now(timezone.utc).isoformat(),
        "version": args.version,
        "osm_source": str(args.osm),
        "dem_source": str(dem_path) if dem_path else None,
        "n_nodes": G.number_of_nodes(),
        "n_edges": G.number_of_edges(),
        "n_nodes_with_elev": n_z,
        "n_osm_features": len(gdf),
        **stats,
    }
    with open(out_dir / "graph.meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    # also copy meta to interim
    interim = INTERIM_DIR / "drain_graph" / args.version
    interim.mkdir(parents=True, exist_ok=True)
    with open(interim / "graph.meta.json", "w", encoding="utf-8") as f:
        json.dump(meta, f, indent=2)
    print(f"Wrote {graphml}")
    print(f"Meta → {out_dir / 'graph.meta.json'}")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

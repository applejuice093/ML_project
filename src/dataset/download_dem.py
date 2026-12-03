"""Download / document DEM for Vijayawada–Budameru bbox.

Primary: OpenTopography Global DEM API (SRTM / Copernicus) if OPENTOPOGRAPHY_API_KEY
is set. Fallback: documented Copernicus GLO-30 / SRTM manual steps + optional
elevation package clip.

No paid API required for the manual path.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

from config import RAW_DIR, ensure_dirs, get_bbox, load_storm_catalog

OPENTOPO_URL = "https://portal.opentopography.org/API/globaldem"

COPERNICUS_NOTES = """
Manual Copernicus DEM (GLO-30) — preferred for thesis quality
=============================================================
1. Create a free account at https://dataspace.copernicus.eu/
2. Open Copernicus Browser / DEM download, or use CDSE S3/STAC for
   Copernicus DEM GLO-30 tiles covering lon 80.56–80.70, lat 16.45–16.57
   (approx. tiles around E080N16 / similar naming depending on product).
3. Download GeoTIFF(s), place under:
     data/raw/dem/
   Suggested filename:
     copernicus_glo30_vijayawada_bbox.tif
4. Record product id / download date in dem_source.meta.json (this script
   can write a stub meta file with --document-only).

Alternative free sources
------------------------
- OpenTopography Global DEM API (SRTMGL1 / COP30) — needs free API key:
    export OPENTOPOGRAPHY_API_KEY=...
    python download_dem.py --dataset COP30
- USGS EarthExplorer / NASA Earthdata SRTM 1-arcsec
- `pip install elevation` then:
    eio clip -o data/raw/dem/srtm_bbox.tif --bounds 80.56 16.45 80.70 16.57
  (requires GDAL; may need local install on Windows)
"""


def try_opentopo(bbox: dict, dataset: str, api_key: str, out: Path) -> bool:
    params = {
        "demtype": dataset,
        "south": bbox["min_lat"],
        "north": bbox["max_lat"],
        "west": bbox["min_lon"],
        "east": bbox["max_lon"],
        "outputFormat": "GTiff",
        "API_Key": api_key,
    }
    print(f"Requesting OpenTopography {dataset} …")
    try:
        r = requests.get(OPENTOPO_URL, params=params, timeout=300, stream=True)
    except requests.RequestException as e:
        # requests puts the full URL (including API_Key) in its messages.
        print(f"OpenTopography request failed: {redact(str(e), api_key)}", file=sys.stderr)
        return False
    if r.status_code != 200:
        print(
            f"OpenTopography HTTP {r.status_code}: {redact(r.text[:500], api_key)}",
            file=sys.stderr,
        )
        return False
    try:
        size = stream_to_file(r.iter_content(chunk_size=1 << 20), out)
    except (OSError, requests.RequestException) as e:
        print(f"DEM download interrupted: {redact(str(e), api_key)}", file=sys.stderr)
        return False
    if not is_tiff(out):
        # OpenTopography can answer 200 with an error page instead of a raster;
        # don't leave it where build_drain_graph.py would treat it as a DEM.
        head = out.read_bytes()[:200].decode("utf-8", "replace")
        out.unlink(missing_ok=True)
        print(
            f"OpenTopography response is not a GeoTIFF: {redact(head, api_key)}",
            file=sys.stderr,
        )
        return False
    print(f"Wrote DEM → {out} ({size} bytes)")
    return True


TIFF_MAGIC = (b"II*\x00", b"MM\x00*", b"II+\x00", b"MM\x00+")  # TIFF / BigTIFF


def is_tiff(path: Path) -> bool:
    """True if ``path`` starts with a TIFF or BigTIFF byte-order header."""
    try:
        with open(path, "rb") as f:
            return f.read(4) in TIFF_MAGIC
    except OSError:
        return False


def redact(text: str, secret: str) -> str:
    """Replace ``secret`` in ``text`` so API keys never reach the console."""
    return text.replace(secret, "***") if secret else text


def stream_to_file(chunks, out: Path) -> int:
    """Write byte ``chunks`` to ``out`` atomically and return the byte count.

    Data goes to ``<out>.part`` first and is renamed only after the stream
    finishes, so an interrupted download never leaves a truncated .tif that
    build_drain_graph.py would pick up as a valid DEM.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(out.name + ".part")
    size = 0
    try:
        with open(tmp, "wb") as f:
            for chunk in chunks:
                if chunk:
                    f.write(chunk)
                    size += len(chunk)
        tmp.replace(out)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return size


def dem_out_warning(out: Path, dem_dir: Path) -> str | None:
    """Explain why build_drain_graph.py will not find ``out`` by itself.

    The graph build only auto-picks ``*.tif``/``*.tiff`` files directly in
    ``data/raw/dem/``; anything else silently produced a graph with no
    elevations unless ``--dem`` was passed.
    """
    reasons = []
    if out.suffix.lower() not in (".tif", ".tiff"):
        reasons.append(f"it does not end in .tif/.tiff (got {out.suffix or 'no suffix'!r})")
    if out.resolve().parent != dem_dir.resolve():
        reasons.append(f"it is not directly inside {dem_dir}")
    if not reasons:
        return None
    return (
        f"Note: build_drain_graph.py will not pick up {out} automatically because "
        + " and ".join(reasons)
        + f"; pass --dem {out} when building the graph."
    )


def write_meta(path: Path, payload: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download or document DEM")
    parser.add_argument(
        "--dataset",
        default="COP30",
        choices=["COP30", "SRTMGL1", "SRTMGL3", "AW3D30"],
        help="OpenTopography demtype",
    )
    parser.add_argument(
        "--document-only",
        action="store_true",
        help="Only write README + meta stub (no download)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
    )
    args = parser.parse_args()
    ensure_dirs()
    catalog = load_storm_catalog()
    bbox = get_bbox(catalog)
    dem_dir = RAW_DIR / "dem"
    readme = dem_dir / "README_DEM.md"
    readme.write_text(COPERNICUS_NOTES.strip() + "\n", encoding="utf-8")
    print(f"Wrote {readme}")

    out = args.out or (dem_dir / f"opentopo_{args.dataset.lower()}_vijayawada_bbox.tif")
    note = dem_out_warning(out, dem_dir)
    if note and not args.document_only:
        print(note, file=sys.stderr)
    meta_path = dem_dir / "dem_source.meta.json"
    meta = {
        "updated_at_utc": datetime.now(timezone.utc).isoformat(),
        "bbox": bbox,
        "preferred": "Copernicus GLO-30 (manual CDSE)",
        "opentopo_dataset": args.dataset,
        "status": "pending",
    }

    if args.document_only:
        meta["status"] = "document_only"
        write_meta(meta_path, meta)
        print(COPERNICUS_NOTES)
        return

    api_key = os.environ.get("OPENTOPOGRAPHY_API_KEY", "").strip()
    if not api_key:
        meta["status"] = "no_api_key"
        meta["message"] = (
            "Set OPENTOPOGRAPHY_API_KEY or place a GeoTIFF manually; see README_DEM.md"
        )
        write_meta(meta_path, meta)
        print("No OPENTOPOGRAPHY_API_KEY — wrote documentation only.")
        print(COPERNICUS_NOTES)
        return

    ok = try_opentopo(bbox, args.dataset, api_key, out)
    meta["status"] = "downloaded" if ok else "download_failed"
    meta["path"] = str(out) if ok else None
    write_meta(meta_path, meta)


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    main()

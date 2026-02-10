"""
Brussels vegetation point cloud pipeline.

Downloads LiDAR tiles from the UrbIS Brussels 2021 Atom feed, filters
vegetation points (ASPRS classes 3/4/5), applies geoid correction
(TAW -> ellipsoidal height), and converts to 3D Tiles tilesets.

Produces two output tilesets:
  - Full resolution
  - 4x downsampled

Original tiles are deleted after processing to preserve disk space.

Usage:
    python filter_vegetation.py

Source: https://urbisdownload.datastore.brussels/atomfeed/ff1124e1-424e-11ee-b156-00090ffe0001-en.xml
"""

import os
import subprocess
import shutil
import zipfile
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from xml.etree import ElementTree as ET

import laspy
import numpy as np
import pyproj
from pyproj import Transformer

# --- Configuration ---
ATOM_FEED_URL = (
    "https://urbisdownload.datastore.brussels/atomfeed/"
    "ff1124e1-424e-11ee-b156-00090ffe0001-en.xml"
)

DATA_DIR = Path("data")
VEG_FULL_DIR = DATA_DIR / "vegetation_full"
VEG_DS4_DIR = DATA_DIR / "vegetation_ds4"
TILESET_FULL_DIR = DATA_DIR / "3dtiles_vegetation_full"
TILESET_DS4_DIR = DATA_DIR / "3dtiles_vegetation_ds4"
TILESET_FULL_ZIP = DATA_DIR / "3dtiles_vegetation_full.zip"
TILESET_DS4_ZIP = DATA_DIR / "3dtiles_vegetation_ds4.zip"

# ASPRS Standard LiDAR Point Classification codes for vegetation
VEGETATION_CLASSES = [3, 4, 5]  # Low, Medium, High Vegetation

# Coordinate Reference Systems (EPSG codes)
CRS_IN = 31370   # Belgian Lambert 72
CRS_OUT = 4978   # ECEF (required by 3D Tiles)
CRS_IN_COMPOUND = 6190  # EPSG:6190 = BD72 / Belgian Lambert 72 + TAW height

# py3dtiles Docker image
PY3DTILES_IMAGE = "registry.gitlab.com/py3dtiles/py3dtiles:v12.0.0"

DOWNSAMPLE_FACTOR = 4


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_tile_urls(feed_url: str) -> list[str]:
    """Parse the Atom XML feed and return all .zip download URLs."""

    print(f"Fetching tile list from:\n  {feed_url}")
    with urlopen(feed_url) as resp:
        tree = ET.parse(resp)

    ns = {"atom": "http://www.w3.org/2005/Atom"}
    urls = [
        link.get("href")
        for link in tree.findall(".//atom:entry/atom:link[@rel='section']", ns)
        if link.get("href", "").endswith(".zip")
    ]
    print(f"  Found {len(urls)} tiles\n")
    return urls


def compute_geoid_undulation(x: float, y: float) -> float:
    """Compute TAW-to-ellipsoid geoid undulation at a Lambert 72 coordinate."""

    pyproj.network.set_network_enabled(True)
    t = Transformer.from_crs(
        f"EPSG:{CRS_IN_COMPOUND}",
        "EPSG:4979",
        always_xy=True,
    )
    _, _, h_ellipsoidal = t.transform(x, y, 0.0)
    return h_ellipsoidal


def download_and_extract_las(zip_url: str, dest_dir: Path) -> Path | None:
    """Download a zip, extract the .las file, return its path."""

    dest_dir.mkdir(parents=True, exist_ok=True)
    try:
        with urlopen(zip_url) as resp:
            data = BytesIO(resp.read())
    except Exception as e:
        print(f"    Download failed: {e}")
        return None

    with zipfile.ZipFile(data) as zf:
        las_names = [n for n in zf.namelist() if n.lower().endswith(".las")]
        if not las_names:
            print("    No .las file in zip")
            return None
        zf.extract(las_names[0], dest_dir)
        return dest_dir / las_names[0]


def filter_vegetation_tile(
    las_path: Path,
    out_full: Path,
    out_ds4: Path,
    classes: list[int],
    geoid_n: float,
    ds_factor: int,
) -> tuple[int, int, int]:
    """Filter vegetation from a single tile, write full + downsampled LAZ.

    Returns (total_points, veg_full_points, veg_ds4_points).
    """

    las = laspy.read(str(las_path))
    total = len(las.points)

    mask = np.isin(las.classification, classes)
    veg_count = mask.sum()

    if veg_count == 0:
        return total, 0, 0

    # --- Full resolution ---
    out_full.parent.mkdir(parents=True, exist_ok=True)
    veg_full = laspy.LasData(las.header)
    veg_full.points = las.points[mask]
    veg_full.z = veg_full.z + geoid_n
    veg_full.write(str(out_full))

    # --- Downsampled ---
    out_ds4.parent.mkdir(parents=True, exist_ok=True)
    veg_indices = np.where(mask)[0][::ds_factor]
    veg_ds4 = laspy.LasData(las.header)
    veg_ds4.points = las.points[veg_indices]
    veg_ds4.z = veg_ds4.z + geoid_n
    veg_ds4.write(str(out_ds4))

    return total, veg_count, len(veg_indices)


def convert_to_3dtiles(laz_dir: Path, out_dir: Path) -> None:
    """Convert all LAZ files in a directory to a single 3D Tiles tileset."""

    laz_dir_resolved = laz_dir.resolve()
    out_dir_resolved = out_dir.resolve()

    laz_files = sorted(laz_dir_resolved.glob("*.laz"))
    if not laz_files:
        print(f"  No LAZ files found in {laz_dir}")
        return

    print(f"  Converting {len(laz_files)} LAZ files -> {out_dir}")
    out_dir_resolved.mkdir(parents=True, exist_ok=True)

    # Build container paths for each LAZ file
    container_input = "/app/input"
    container_output = "/app/output"

    cmd = [
        "docker", "run", "--rm",
        "--mount", f"type=bind,source={laz_dir_resolved},target={container_input},readonly",
        "--mount", f"type=bind,source={out_dir_resolved},target={container_output}",
        PY3DTILES_IMAGE,
        "convert",
        *[f"{container_input}/{f.name}" for f in laz_files],
        "--out", container_output,
        "--srs_in", str(CRS_IN),
        "--srs_out", str(CRS_OUT),
        "--jobs", "4",
        "--overwrite",
    ]

    subprocess.run(cmd, check=True)
    print(f"  Tileset written to {out_dir / 'tileset.json'}")


def compress_dir(src_dir: Path, zip_path: Path) -> None:
    """Compress a directory into a zip archive."""

    print(f"  Compressing {src_dir} -> {zip_path}")
    zip_path.parent.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in sorted(src_dir.rglob("*")):
            if file.is_file():
                zf.write(file, file.relative_to(src_dir.parent))

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"  Done. Archive size: {size_mb:.1f} MB")


# ---------------------------------------------------------------------------
# Main pipeline
# ---------------------------------------------------------------------------

def main() -> None:
    # 1. Parse tile URLs from Atom feed
    tile_urls = parse_tile_urls(ATOM_FEED_URL)

    # 2. Compute geoid undulation once (Brussels centre ~ 150000, 170000)
    geoid_n = compute_geoid_undulation(150000, 170000)
    print(f"Geoid undulation (TAW -> ellipsoid): +{geoid_n:.3f} m\n")

    # 3. Download, filter, and save vegetation for each tile
    tmp_dir = DATA_DIR / "_tmp_tiles"
    total_points_all = 0
    total_veg_full = 0
    total_veg_ds4 = 0
    processed = 0
    skipped = 0

    for i, url in enumerate(tile_urls, 1):
        tile_name = Path(url).stem  # e.g. PointCloud_31370_LAS_149175_20210910
        short_name = tile_name.split("_LAS_")[1].split("_")[0] if "_LAS_" in tile_name else tile_name

        print(f"[{i}/{len(tile_urls)}] Tile {short_name}")

        # Check if already processed
        out_full = VEG_FULL_DIR / f"{short_name}.laz"
        out_ds4 = VEG_DS4_DIR / f"{short_name}.laz"
        if out_full.exists() and out_ds4.exists():
            print("    Already processed, skipping download")
            processed += 1
            continue

        # Download & extract
        print(f"    Downloading...")
        las_path = download_and_extract_las(url, tmp_dir)
        if las_path is None:
            skipped += 1
            continue

        # Filter vegetation
        tp, vf, vd = filter_vegetation_tile(
            las_path, out_full, out_ds4,
            VEGETATION_CLASSES, geoid_n, DOWNSAMPLE_FACTOR,
        )
        total_points_all += tp
        total_veg_full += vf
        total_veg_ds4 += vd

        if vf == 0:
            print(f"    {tp:,} points, no vegetation")
        else:
            print(f"    {tp:,} pts -> {vf:,} veg ({100*vf/tp:.0f}%) / {vd:,} ds4")

        # Delete original tile
        las_path.unlink(missing_ok=True)
        processed += 1

    # Clean up temp directory
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir)

    print(f"\n{'='*60}")
    print(f"Download & filter complete:")
    print(f"  Tiles processed: {processed}, skipped: {skipped}")
    print(f"  Total points:    {total_points_all:,}")
    print(f"  Vegetation full: {total_veg_full:,}")
    print(f"  Vegetation ds4:  {total_veg_ds4:,}")
    print(f"{'='*60}\n")

    # 4. Convert to 3D Tiles
    print("Converting full-resolution vegetation to 3D Tiles...")
    convert_to_3dtiles(VEG_FULL_DIR, TILESET_FULL_DIR)

    print("\nConverting 4x-downsampled vegetation to 3D Tiles...")
    convert_to_3dtiles(VEG_DS4_DIR, TILESET_DS4_DIR)

    # 5. Compress tilesets
    print("\nCompressing tilesets...")
    compress_dir(TILESET_FULL_DIR, TILESET_FULL_ZIP)
    compress_dir(TILESET_DS4_DIR, TILESET_DS4_ZIP)

    # 6. Clean up intermediate LAZ files
    print("\nCleaning up intermediate vegetation LAZ files...")
    shutil.rmtree(VEG_FULL_DIR, ignore_errors=True)
    shutil.rmtree(VEG_DS4_DIR, ignore_errors=True)

    print("\nAll done!")


if __name__ == "__main__":
    main()

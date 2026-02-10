# Brussels Vegetation Point Cloud Pipeline

Extracts vegetation from the [Brussels 2021 Airborne LiDAR](https://urbisdownload.datastore.brussels/atomfeed/ff1124e1-424e-11ee-b156-00090ffe0001-en.xml) point cloud tiles and converts them to [3D Tiles](https://www.ogc.org/standard/3dtiles/) tilesets.

## What it does

1. **Downloads** ~160 LiDAR tiles covering the Brussels-Capital Region from the UrbIS open data portal
2. **Filters** vegetation points using ASPRS classification codes (3: Low, 4: Medium, 5: High Vegetation)
3. **Applies geoid correction** (TAW orthometric → WGS84 ellipsoidal height, ~+43m) so the tileset is placed at the correct altitude
4. **Converts** to 3D Tiles via the [py3dtiles](https://gitlab.com/py3dtiles/py3dtiles) Docker image
5. **Produces two tilesets**: full resolution and 4× downsampled
6. **Compresses** each tileset into a zip archive
7. **Cleans up** intermediate files to preserve disk space

## Prerequisites

- **Python 3.12+**
- **[uv](https://docs.astral.sh/uv/)** (for dependency management)
- **Docker** (for py3dtiles conversion)

## Setup

```bash
uv venv .venv
uv pip install laspy[lazrs] numpy pyproj
```

## Usage

```bash
source .venv/bin/activate
python filter_vegetation.py
```

The script is **resume-safe** — if interrupted, re-running it will skip tiles that have already been processed.

## Output

```
data/
├── 3dtiles_vegetation_full/      # Full-resolution tileset
├── 3dtiles_vegetation_full.zip
├── 3dtiles_vegetation_ds4/       # 4× downsampled tileset
└── 3dtiles_vegetation_ds4.zip
```

## Configuration

Key parameters at the top of `filter_vegetation.py`:

| Parameter            | Default | Description                                    |
|----------------------|---------|------------------------------------------------|
| `VEGETATION_CLASSES` | 3, 4, 5 | ASPRS classification codes to keep            |
| `CRS_IN`             | 31370   | Input CRS (Belgian Lambert 72)                 |
| `CRS_OUT`            | 4978    | Output CRS (ECEF, required by 3D Tiles)        |
| `CRS_IN_COMPOUND`    | 6190    | Compound CRS for geoid undulation calculation   |
| `DOWNSAMPLE_FACTOR`  | 4       | Keep every Nth point for the downsampled output |

## Data source

- **Airborne LiDAR pointcloud — 2021**, Brussels-Capital Region
- Provider: [Paradigm / UrbIS](https://datastore.brussels)
- CRS: EPSG:31370 (Belgian Lambert 72), vertical datum: TAW
- License: No limitations to public access

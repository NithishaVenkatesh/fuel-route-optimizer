"""Build data/us_boundary.wkb from the Census cartographic boundary (public domain).

Input: cb_2024_us_nation_5m.shp from
  https://www2.census.gov/geo/tiger/GENZ2024/shp/cb_2024_us_nation_5m.zip
Usage: python scripts/build_boundary.py <path/to/cb_2024_us_nation_5m.shp>
"""

from __future__ import annotations

import sys
from pathlib import Path

import shapefile
import shapely
from shapely.geometry import shape

OUT = Path(__file__).resolve().parent.parent / "data" / "us_boundary.wkb"
# ~200 m in degrees: absorbs coastline generalisation (piers, barrier islands)
# without reaching across the Canadian or Mexican border towns.
BUFFER_DEG = 0.002


def main(shp: str, out: Path = OUT) -> None:
    reader = shapefile.Reader(shp)
    geom = shapely.union_all([shape(s.__geo_interface__) for s in reader.shapes()])
    geom = shapely.simplify(geom.buffer(BUFFER_DEG), 0.0005)
    out.write_bytes(shapely.to_wkb(geom))
    print(f"{out.name}: {out.stat().st_size} bytes, valid={geom.is_valid}")


if __name__ == "__main__":
    main(sys.argv[1])

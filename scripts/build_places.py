"""Build data/places.csv.gz and data/zcta.csv.gz from public-domain/CC-BY sources.

Inputs (download once, not committed):
  Census 2024 Gazetteer places + ZCTA:
    https://www2.census.gov/geo/docs/maps-data/data/gazetteer/2024_Gazetteer/
  GeoNames US.zip and CA.zip (CC-BY 4.0): https://download.geonames.org/export/dump/

Usage: python scripts/build_places.py <places.txt> <zcta.txt> <geonames US.txt> <geonames CA.txt>
"""

from __future__ import annotations

import csv
import gzip
import math
import sys
from pathlib import Path

import shapely

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from routing.geo.names import normalise_place, strip_census_suffix


def _miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    h = (
        math.sin((p2 - p1) / 2) ** 2
        + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    )
    return 2 * 3958.76 * math.asin(math.sqrt(h))


GEONAMES_CA_ADMIN = {
    "01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS", "08": "ON",
    "09": "PE", "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU",
}  # fmt: skip
OUT = Path(__file__).resolve().parent.parent / "data"


def main(places_txt: str, zcta_txt: str, us_txt: str, ca_txt: str) -> None:
    """Census incorporated places/CDPs are authoritative for *which* town a name means.

    GeoNames populations are unreliable for picking among homonyms (it lists a hamlet
    near Lancaster as bigger than Geneva, OH), so it only:
      * fills names the Census doesn't have (hamlets, Canada);
      * replaces a Census point that falls in water (Corpus Christi's internal point
        is in the bay) with the nearest same-name GeoNames point within 15 miles.
    """
    census: dict[tuple[str, str], tuple[float, float]] = {}
    with open(places_txt, encoding="utf-8") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            r = {k.strip(): v.strip() for k, v in r.items()}
            key = (normalise_place(strip_census_suffix(r["NAME"])), r["USPS"])
            census.setdefault(key, (float(r["INTPTLAT"]), float(r["INTPTLONG"])))

    geonames: dict[tuple[str, str], list[tuple[float, float, int]]] = {}
    for path, country in ((us_txt, "US"), (ca_txt, "CA")):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                f = line.rstrip("\n").split("\t")
                if f[6] != "P":
                    continue
                state = f[10] if country == "US" else GEONAMES_CA_ADMIN.get(f[10])
                if not state:
                    continue
                names = {f[1], f[2]}
                # "Greater Sudbury" is what the fuel sheet calls "Sudbury".
                names |= {n[len("Greater ") :] for n in names if n.startswith("Greater ")}
                for nm in names:
                    geonames.setdefault((normalise_place(nm), state), []).append(
                        (float(f[4]), float(f[5]), int(f[14] or 0))
                    )

    land = shapely.from_wkb((OUT / "us_boundary.wkb").read_bytes())
    shapely.prepare(land)
    best: dict[tuple[str, str], tuple[float, float, int, str]] = {}
    for key, (lat, lon) in census.items():
        point = (lat, lon, 0, "census")
        if not shapely.contains_xy(land, lon, lat):
            near = [(_miles(lat, lon, g[0], g[1]), g) for g in geonames.get(key, ())]
            near = [n for n in near if n[0] <= 15]
            if near:
                g = min(near)[1]
                point = (g[0], g[1], g[2], "geonames")
        best[key] = point
    for key, cands in geonames.items():
        if key not in best:
            g = max(cands, key=lambda c: c[2])
            best[key] = (g[0], g[1], g[2], "geonames")

    with gzip.open(OUT / "places.csv.gz", "wt", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["name", "state", "lat", "lon", "pop", "source"])
        for (name, state), (lat, lon, pop, src) in sorted(best.items()):
            w.writerow([name, state, f"{lat:.5f}", f"{lon:.5f}", pop, src])

    with (
        open(zcta_txt, encoding="utf-8") as fh,
        gzip.open(OUT / "zcta.csv.gz", "wt", newline="", encoding="utf-8") as out,
    ):
        w = csv.writer(out)
        w.writerow(["zip", "lat", "lon"])
        for r in csv.DictReader(fh, delimiter="\t"):
            r = {k.strip(): v.strip() for k, v in r.items()}
            w.writerow([r["GEOID"], f"{float(r['INTPTLAT']):.5f}", f"{float(r['INTPTLONG']):.5f}"])
    print(f"places: {len(best)}")


if __name__ == "__main__":
    main(*sys.argv[1:5])

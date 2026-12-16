"""Measure how far off each station-placement method is. Offline, dev only.

Usage: python scripts/measure_placement.py <dir of AllThePlaces *.geojson> [stations.csv]

Two independent references, each used to check the other's method:

  * AllThePlaces store-number matches (the chain's own locator, same brand and
    same store number) are the reference for every *other* method.
  * Stations pinned to the same-brand OpenStreetMap forecourt (exit_poi,
    poi_store) are the reference for the AllThePlaces rules themselves.

Prints n, median, p90, p95 and the share more than 1 mile off, per method. The
uncertainty table in routing/geo/locate.py is set from this output.
"""

from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from routing.data.stations import DATA_DIR
from routing.geo.corridor import haversine_mi
from routing.geo.places import default_index
from routing.geo.pois import PoiIndex

OSM_PINNED = ("exit_poi", "poi_store")


def load_chains(directory: Path) -> PoiIndex:
    features = []
    for f in sorted(directory.glob("*.geojson")):
        features.extend(json.loads(f.read_text())["features"])
    return PoiIndex.from_alltheplaces(features)


def _miles(a: tuple[float, float], b: tuple[float, float]) -> float:
    return float(haversine_mi(np.array(a[0]), np.array(a[1]), np.array(b[0]), np.array(b[1])))


def _row(name: str, errors: list[float]) -> str:
    if not errors:
        return f"{name:24s} n=   0"
    e = np.array(errors)
    p50, p90, p95 = np.percentile(e, [50, 90, 95])
    return (
        f"{name:24s} n={len(e):4d}  median {p50:5.2f}  p90 {p90:5.2f}  p95 {p95:5.2f}  "
        f">1 mi {np.mean(e > 1):6.1%}"
    )


def main(atp_dir: str, stations_csv: str = str(DATA_DIR / "stations.csv")) -> None:
    chains = load_chains(Path(atp_dir))
    places = default_index()
    with open(stations_csv, newline="", encoding="utf-8") as fh:
        rows = [r for r in csv.DictReader(fh) if r["lat"]]

    by_method: dict[str, list[float]] = defaultdict(list)
    chain_vs_osm: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        town = places.city(r["city"], r["state"])
        if town is None:
            continue
        here = (float(r["lat"]), float(r["lon"]))
        store = chains.by_store_number(town.lat, town.lon, r["name"])
        if store is not None:
            by_method[r["method"]].append(_miles(here, store))
        if r["method"] in OSM_PINNED:
            if store is not None:
                chain_vs_osm["chain_store"].append(_miles(here, store))
            unique = chains.by_unique_name(town.lat, town.lon, r["name"])
            if unique is not None:
                chain_vs_osm["chain_unique"].append(_miles(here, unique))

    print("Each method against AllThePlaces store-number matches (miles):")
    for method, errors in sorted(by_method.items(), key=lambda kv: -len(kv[1])):
        print("  " + _row(method, errors))
    print("AllThePlaces rules against OpenStreetMap-pinned stations (miles):")
    for method, errors in chain_vs_osm.items():
        print("  " + _row(method, errors))


if __name__ == "__main__":
    main(*sys.argv[1:3])

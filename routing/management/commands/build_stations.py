"""Build data/stations.csv: the price sheet plus a location for every station.

Offline, run when the sheet or the OSM extracts change:

  python manage.py build_stations --exits-dir <dir of ST.json> --osm-fuel <us_fuel.json> \
      [--roads <roads.jsonl>] [--chains-dir <dir of AllThePlaces *.geojson>]

Exits come from per-state Overpass/Geofabrik extracts (motorway_junction + parent
ways); OSM fuel stations from one Overpass amenity=fuel query; roads (optional)
are the OSM ways near each station's town whose ref or name its address mentions
(extracted from Geofabrik/openstreetmap.fr PBFs); chains (optional) are
AllThePlaces spider outputs, the chains' own store locators with their store
numbers (https://www.alltheplaces.xyz, CC0). None is needed at runtime: the
output CSV is committed.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandParser

from routing.data.prices import load_prices
from routing.data.stations import COLUMNS, DATA_DIR
from routing.geo.exits import ExitIndex
from routing.geo.locate import coverage, locate_station
from routing.geo.places import default_index
from routing.geo.pois import PoiIndex
from routing.geo.road_place import RoadIndex


class Command(BaseCommand):
    help = "Locate every station in the fuel price sheet and write data/stations.csv"

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--exits-dir", type=Path, required=True)
        parser.add_argument("--osm-fuel", type=Path, required=True)
        parser.add_argument("--roads", type=Path, default=None)
        parser.add_argument("--chains-dir", type=Path, default=None)
        parser.add_argument("--prices", type=Path, default=DATA_DIR / "fuel_prices.csv")
        parser.add_argument("--overrides", type=Path, default=DATA_DIR / "station_overrides.csv")
        parser.add_argument("--out", type=Path, default=DATA_DIR / "stations.csv")

    def handle(self, *args: Any, **opts: Any) -> None:
        prices = load_prices(opts["prices"])
        exits = ExitIndex.from_dir(opts["exits_dir"])
        pois = PoiIndex.from_overpass(json.loads(opts["osm_fuel"].read_text())["elements"])
        overrides: dict[int, tuple[float, float, float]] = {}
        if opts["overrides"].exists():
            with opts["overrides"].open(newline="") as fh:
                for r in csv.DictReader(fh):
                    unc = float(r.get("uncertainty_mi") or 0.1)
                    overrides[int(r["opis_id"])] = (float(r["lat"]), float(r["lon"]), unc)

        roads = RoadIndex.from_jsonl(opts["roads"]) if opts["roads"] else None
        chains = None
        if opts["chains_dir"]:
            features = []
            for f in sorted(opts["chains_dir"].glob("*.geojson")):
                features.extend(json.loads(f.read_text())["features"])
            chains = PoiIndex.from_alltheplaces(features)
        places = default_index()
        located = [locate_station(s, places, exits, pois, overrides, roads, chains) for s in prices]

        with opts["out"].open("w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(COLUMNS)
            for x in located:
                s = x.station
                w.writerow(
                    [
                        s.opis_id, s.name, s.address, s.city, s.state, s.country,
                        f"{s.price:.6f}", f"{s.price_min:.6f}", f"{s.price_max:.6f}", s.n_quotes,
                        "" if x.lat is None else f"{x.lat:.6f}",
                        "" if x.lon is None else f"{x.lon:.6f}",
                        x.method, x.uncertainty_mi,
                    ]
                )  # fmt: skip

        total = len(located)
        self.stdout.write(f"{total} stations -> {opts['out']}")
        for method, n in coverage(located).most_common():
            self.stdout.write(f"  {method:12s} {n:5d}  {n / total:6.1%}")

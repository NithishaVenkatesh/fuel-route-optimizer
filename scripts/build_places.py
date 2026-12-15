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
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from routing.geo.names import normalise_place, strip_census_suffix

GEONAMES_CA_ADMIN = {
    "01": "AB", "02": "BC", "03": "MB", "04": "NB", "05": "NL", "07": "NS", "08": "ON",
    "09": "PE", "10": "QC", "11": "SK", "12": "YT", "13": "NT", "14": "NU",
}  # fmt: skip
OUT = Path(__file__).resolve().parent.parent / "data"


def main(places_txt: str, zcta_txt: str, us_txt: str, ca_txt: str) -> None:
    best: dict[tuple[str, str], tuple[float, float, int, str]] = {}

    def offer(key: tuple[str, str], lat: float, lon: float, pop: int, src: str) -> None:
        cur = best.get(key)
        # GeoNames wins: its point is the town centre. The Census "internal point"
        # can sit in a bay (Corpus Christi, Portland ME), which is neither on land
        # nor routable. Within a source the bigger place wins.
        rank = (src == "geonames", pop)
        if cur is None or rank > (cur[3] == "geonames", cur[2]):
            best[key] = (lat, lon, pop, src)

    with open(places_txt, encoding="utf-8") as fh:
        for r in csv.DictReader(fh, delimiter="\t"):
            r = {k.strip(): v.strip() for k, v in r.items()}
            name = normalise_place(strip_census_suffix(r["NAME"]))
            offer((name, r["USPS"]), float(r["INTPTLAT"]), float(r["INTPTLONG"]), 0, "census")

    for path, country in ((us_txt, "US"), (ca_txt, "CA")):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                f = line.rstrip("\n").split("\t")
                if f[6] != "P":
                    continue
                state = f[10] if country == "US" else GEONAMES_CA_ADMIN.get(f[10])
                if not state:
                    continue
                pop = int(f[14] or 0)
                names = {f[1], f[2]}
                # "Greater Sudbury" is what the fuel sheet calls "Sudbury".
                names |= {n[len("Greater ") :] for n in names if n.startswith("Greater ")}
                for nm in names:
                    offer((normalise_place(nm), state), float(f[4]), float(f[5]), pop, "geonames")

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

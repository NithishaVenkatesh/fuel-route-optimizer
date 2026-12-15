"""Offline lookup of US/Canadian places and US ZIP centroids.

Backed by data/places.csv.gz (Census 2024 Gazetteer + GeoNames) and data/zcta.csv.gz.
Used both to place fuel stations at build time and to resolve "City, ST" or ZIP
inputs at request time without calling a geocoding API.
"""

from __future__ import annotations

import csv
import gzip
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .names import compact, normalise_place

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"


@dataclass(frozen=True, slots=True)
class Place:
    lat: float
    lon: float
    source: str


class PlaceIndex:
    def __init__(self, places_path: Path, zcta_path: Path) -> None:
        self._exact: dict[tuple[str, str], Place] = {}
        self._compact: dict[tuple[str, str], Place] = {}
        self._zip: dict[str, Place] = {}
        with gzip.open(places_path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                p = Place(float(r["lat"]), float(r["lon"]), r["source"])
                self._exact[(r["name"], r["state"])] = p
                # First writer wins; rows are sorted, so this is deterministic.
                self._compact.setdefault((compact(r["name"]), r["state"]), p)
        with gzip.open(zcta_path, "rt", encoding="utf-8") as fh:
            for r in csv.DictReader(fh):
                self._zip[r["zip"]] = Place(float(r["lat"]), float(r["lon"]), "zcta")

    def city(self, name: str, state: str) -> Place | None:
        key = (normalise_place(name), state.strip().upper())
        return self._exact.get(key) or self._compact.get((compact(key[0]), key[1]))

    def zip(self, code: str) -> Place | None:
        code = code.strip()
        if len(code) == 10 and code[5] == "-":  # ZIP+4
            code = code[:5]
        return self._zip.get(code) if len(code) == 5 and code.isdigit() else None

    def __len__(self) -> int:
        return len(self._exact)


@cache
def default_index() -> PlaceIndex:
    return PlaceIndex(DATA_DIR / "places.csv.gz", DATA_DIR / "zcta.csv.gz")

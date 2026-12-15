"""Pin stations to the exact OSM fuel station (amenity=fuel) where we can.

Used offline when building data/stations.csv:
  * refine(): an exit pin -> the same-brand forecourt within 1 mile of that exit;
  * by_store_number(): "KWIK TRIP #796" -> the POI whose ref/branch/name carries
    exactly 796 and shares a name token, near the station's city;
  * by_unique_name(): exactly one same-name POI close to the city point.
Research showed name-only matches over a 15-mile radius were wrong a third of the
time, so the unique-name tier is kept to 5 miles.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import numpy as np

from .corridor import haversine_mi

_STOP_WORDS = """
TRAVEL CENTER CENTERS CENTRE PLAZA STOP STOPS STOPPING TRUCK TRUCKSTOP FOOD MART STORE
INC LLC THE OF AND FUEL FUELS GAS STATION SHOP COUNTRY GENERAL AUTO TRAVELCENTER
TRAVELCENTERS MARKET MINI EXPRESS
"""
STOP_WORDS = frozenset(_STOP_WORDS.split())
REFINE_RADIUS_MI = 1.0
STORE_NUMBER_RADIUS_MI = 15.0
UNIQUE_NAME_RADIUS_MI = 5.0
_CELL = 0.25  # degrees; candidate lookups scan the 3x3 neighbourhood


def name_tokens(text: str) -> frozenset[str]:
    words = re.findall(r"[A-Z0-9]+", text.upper().replace("'", ""))
    return frozenset(w for w in words if w not in STOP_WORDS and not w.isdigit() and len(w) > 1)


def store_number(text: str) -> str | None:
    m = re.search(r"#\s*(\d+)", text)
    return m.group(1).lstrip("0") or "0" if m else None


@dataclass(frozen=True, slots=True)
class Poi:
    lat: float
    lon: float
    tokens: frozenset[str]
    numbers: frozenset[str]  # store numbers carried in ref/branch/name, exact


class PoiIndex:
    def __init__(self, pois: Iterable[Poi]) -> None:
        self._grid: dict[tuple[int, int], list[Poi]] = defaultdict(list)
        for p in pois:
            self._grid[(int(p.lat // _CELL), int(p.lon // _CELL))].append(p)

    @classmethod
    def from_overpass(cls, elements: Iterable[dict[str, Any]]) -> PoiIndex:
        pois = []
        for e in elements:
            tags = e.get("tags", {})
            if "lat" in e:
                lat, lon = e["lat"], e["lon"]
            elif "center" in e:
                lat, lon = e["center"]["lat"], e["center"]["lon"]
            else:
                continue
            label = " ".join(
                filter(None, (tags.get("name"), tags.get("brand"), tags.get("operator")))
            )
            numbers = set()
            for key in ("ref", "branch"):
                if tags.get(key, "").strip().isdigit():
                    numbers.add(tags[key].strip().lstrip("0") or "0")
            for k in ("name", "branch"):
                if n := store_number(tags.get(k, "")):
                    numbers.add(n)
            pois.append(Poi(float(lat), float(lon), name_tokens(label), frozenset(numbers)))
        return cls(pois)

    def near(self, lat: float, lon: float, radius_mi: float) -> list[tuple[float, Poi]]:
        ci, cj = int(lat // _CELL), int(lon // _CELL)
        span = int(radius_mi / 69.0 / _CELL / max(np.cos(np.radians(lat)), 0.2)) + 1
        found = [
            p
            for di in range(-span, span + 1)
            for dj in range(-span, span + 1)
            for p in self._grid.get((ci + di, cj + dj), ())
        ]
        if not found:
            return []
        d = haversine_mi(
            np.full(len(found), lat), np.full(len(found), lon),
            np.array([p.lat for p in found]), np.array([p.lon for p in found]),
        )  # fmt: skip
        return sorted(
            ((float(x), p) for x, p in zip(d, found, strict=True) if x <= radius_mi),
            key=lambda t: t[0],
        )

    def refine(self, lat: float, lon: float, name: str) -> tuple[float, float] | None:
        """Nearest same-brand forecourt within a mile of an exit pin."""
        tokens = name_tokens(name)
        num = store_number(name)
        for _, p in self.near(lat, lon, REFINE_RADIUS_MI):
            if p.tokens & tokens or (num and num in p.numbers):
                return p.lat, p.lon
        return None

    def by_store_number(self, lat: float, lon: float, name: str) -> tuple[float, float] | None:
        num, tokens = store_number(name), name_tokens(name)
        if not num:
            return None
        hits = [
            p
            for _, p in self.near(lat, lon, STORE_NUMBER_RADIUS_MI)
            if num in p.numbers and p.tokens & tokens
        ]
        return (hits[0].lat, hits[0].lon) if hits else None

    def by_unique_name(self, lat: float, lon: float, name: str) -> tuple[float, float] | None:
        tokens = name_tokens(name)
        if not tokens:
            return None
        hits = [p for _, p in self.near(lat, lon, UNIQUE_NAME_RADIUS_MI) if p.tokens & tokens]
        return (hits[0].lat, hits[0].lon) if len(hits) == 1 else None

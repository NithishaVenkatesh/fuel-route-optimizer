"""Decide where each station in the price sheet is, most reliable source first.

  1. exit (+ same-brand forecourt within 1 mi)   uncertainty 0.1 / 0.5 mi
  2. mile marker -> nearest exit on that road      1.5 mi
  3. exact store number at an OSM fuel station     0.2 mi
  4. the only same-name OSM station within 5 mi    2.0 mi
  5. town point                                    10 mi (research: median 2.7, p90 9.3)
  6. manual override file                          as given
Uncertainty widens that station's corridor at query time.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import numpy as np

from routing.data.prices import StationPrice

from .corridor import haversine_mi
from .exits import ExitIndex
from .places import PlaceIndex
from .pois import PoiIndex

MAX_EXIT_FROM_TOWN_MI = 40.0
UNCERTAINTY = {
    "override": 0.1,
    "exit_poi": 0.1,
    "exit": 0.5,
    "mile_marker": 1.5,
    "poi_store": 0.2,
    "poi_name": 2.0,
    "town": 10.0,
}


@dataclass(frozen=True, slots=True)
class Located:
    station: StationPrice
    lat: float | None
    lon: float | None
    method: str
    override_uncertainty_mi: float | None = None

    @property
    def uncertainty_mi(self) -> float:
        if self.override_uncertainty_mi is not None:
            return self.override_uncertainty_mi
        return UNCERTAINTY.get(self.method, 0.0)


def _dist(a: tuple[float, float], b: tuple[float, float]) -> float:
    return float(
        haversine_mi(np.array([a[0]]), np.array([a[1]]), np.array([b[0]]), np.array([b[1]]))[0]
    )


def locate_station(
    s: StationPrice,
    places: PlaceIndex,
    exits: ExitIndex,
    pois: PoiIndex,
    overrides: dict[int, tuple[float, float, float]],
) -> Located:
    if s.opis_id in overrides:
        lat, lon, unc = overrides[s.opis_id]
        return Located(s, lat, lon, "override", unc)

    town = places.city(s.city, s.state)
    hint = (town.lat, town.lon) if town else None

    hit = exits.locate(s.state, s.address, hint=hint)
    if hit and (hint is None or _dist((hit.lat, hit.lon), hint) <= MAX_EXIT_FROM_TOWN_MI):
        if hit.method == "exit":
            refined = pois.refine(hit.lat, hit.lon, s.name)
            if refined:
                return Located(s, *refined, "exit_poi")
            return Located(s, hit.lat, hit.lon, "exit")
        return Located(s, hit.lat, hit.lon, "mile_marker")

    if hint:
        if p := pois.by_store_number(*hint, s.name):
            return Located(s, *p, "poi_store")
        if p := pois.by_unique_name(*hint, s.name):
            return Located(s, *p, "poi_name")
        return Located(s, *hint, "town")
    return Located(s, None, None, "unlocated")


def coverage(located: list[Located]) -> Counter[str]:
    return Counter(x.method for x in located)

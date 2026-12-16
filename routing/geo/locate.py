"""Decide where each station in the price sheet is, most reliable source first.

  0. manual override file                                  as given
  1. exit + same-brand OSM forecourt within 1 mi           exit_poi
  2. same brand + store number in the chain's own locator  chain_store
  3. same brand + store number at an OSM forecourt         poi_store
  4. the only store of the brand within 5 mi (locator)     chain_unique
  5. exit (junction node) / mile marker -> nearest exit    exit, mile_marker
  6. same-brand forecourt where the address's roads cross  crossing_poi
  7. the only same-brand forecourt on the address's road   road_poi
  8. the only same-name OSM station within 5 mi            poi_name
  9. the point where the address's roads cross             crossing
 10. town point                                            town

"Chain's own locator" is AllThePlaces, which scrapes each chain's store finder.

Uncertainty is the measured 95th-percentile error (scripts/measure_placement.py):
every method is checked against stations matched by store number in the chain's
locator, and the locator rules are checked against stations pinned to an OSM
forecourt, so no method grades itself. Run 2026-12-16:

    method        n     median   p95    > 1 mi off
    exit_poi      934   0.03     0.14    1.7%
    chain_store   970   0.03     0.14    1.6%
    poi_store      36   0.02     0.05    0.0%
    chain_unique  767   0.03     0.78    5.0%
    exit          407   0.27     3.12   18.2%
    crossing_poi  103   0.03     2.42   15.5%
    road_poi      107   0.03     8.92   19.6%
    poi_name       80   0.03     5.18   16.2%
    crossing      119   0.50     3.76   34.5%
    town          320   1.97     7.73   75.3%

Several methods are right most of the time and badly wrong otherwise (road_poi:
median 0.03 mi, p95 8.9 mi), so the p95 is what the corridor and the map show.
mile_marker (14 stations, 1 measurable) keeps its prior estimate.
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
from .road_place import RoadIndex, place
from .roads import parse_address

MAX_EXIT_FROM_TOWN_MI = 40.0
UNCERTAINTY = {  # miles, measured p95 rounded up (see above)
    "override": 0.1,
    "exit_poi": 0.2,
    "chain_store": 0.2,
    "poi_store": 0.1,
    "chain_unique": 0.8,
    "exit": 3.2,
    "mile_marker": 1.5,
    "crossing_poi": 2.5,
    "road_poi": 9.0,
    "poi_name": 5.2,
    "crossing": 3.8,
    "town": 7.8,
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
    roads: RoadIndex | None = None,
    chains: PoiIndex | None = None,
) -> Located:
    """chains: the chains' own store locators (AllThePlaces), as a PoiIndex."""
    if s.opis_id in overrides:
        lat, lon, unc = overrides[s.opis_id]
        return Located(s, lat, lon, "override", unc)

    town = places.city(s.city, s.state)
    hint = (town.lat, town.lon) if town else None

    hit = exits.locate(s.state, s.address, hint=hint)
    if hit and hint is not None and _dist((hit.lat, hit.lon), hint) > MAX_EXIT_FROM_TOWN_MI:
        hit = None
    if hit and hit.method == "exit" and (refined := pois.refine(hit.lat, hit.lon, s.name)):
        return Located(s, *refined, "exit_poi")

    if hint:
        if chains is not None and (p := chains.by_store_number(*hint, s.name)):
            return Located(s, *p, "chain_store")
        if p := pois.by_store_number(*hint, s.name):
            return Located(s, *p, "poi_store")
        if chains is not None and (p := chains.by_unique_name(*hint, s.name)):
            return Located(s, *p, "chain_unique")
    if hit:
        return Located(s, hit.lat, hit.lon, hit.method)  # "exit" or "mile_marker"

    if hint:
        on_road = None
        if roads is not None and (groups := parse_address(s.address, s.state)):
            on_road = place(groups, hint, s.name, roads, pois)
        if on_road and on_road.method in ("crossing_poi", "road_poi"):
            return Located(s, on_road.lat, on_road.lon, on_road.method)
        if p := pois.by_unique_name(*hint, s.name):
            return Located(s, *p, "poi_name")
        if on_road and on_road.method == "crossing":
            return Located(s, on_road.lat, on_road.lon, "crossing")
        return Located(s, *hint, "town")
    return Located(s, None, None, "unlocated")


def coverage(located: list[Located]) -> Counter[str]:
    return Counter(x.method for x in located)

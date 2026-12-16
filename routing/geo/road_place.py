"""Place a station on the roads its address names.

    "US-79/SR-6 & FM-485, Hearne TX"  -> where those roads cross, near Hearne
    "US-83, Asherton TX"              -> on US-83 in Asherton; at the same-brand
                                         forecourt on it if there is exactly one

Built offline (build_stations) from OSM road ways near each station's town, so
there is nothing to look up at request time. Geometry work is done in metres
(EPSG:5070 Albers), then converted back to latitude/longitude.

Methods, most precise first (their uncertainty is measured; see locate.py):
  crossing_poi  a forecourt of the same brand, or the only forecourt, at the crossing
  crossing      the crossing point itself
  road_poi      the only same-brand forecourt along the named road in town
  road          the point of the named road nearest the town centre

"road" is reported but locate.py does not use it: measured against stations of
known position it was no better than the town point (p90 5.40 vs 4.67 mi).
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import numpy as np
import shapely
from pyproj import Transformer
from shapely.geometry.base import BaseGeometry

from .pois import PoiIndex, name_tokens
from .roads import RoadGroup, lookup_keys, normalise_street, osm_refs, ref_key

TOWN_RADIUS_M = 12 * 1609.344  # how far from its town point a station may be
CROSSING_POI_M = 250.0  # a forecourt this close to a crossing is "at" it
ROAD_POI_M = 120.0  # a forecourt this close to a road is "on" it
NEAR_MISS_M = 150.0  # roads that come this close count as meeting (mapping gaps)


@cache
def _fwd() -> Transformer:
    return Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)


@cache
def _inv() -> Transformer:
    return Transformer.from_crs("EPSG:5070", "EPSG:4326", always_xy=True)


def to_xy(lat: float, lon: float) -> tuple[float, float]:
    x, y = _fwd().transform(lon, lat)
    return float(x), float(y)


def to_latlon(x: float, y: float) -> tuple[float, float]:
    lon, lat = _inv().transform(x, y)
    return float(lat), float(lon)


@dataclass(frozen=True, slots=True)
class Placement:
    lat: float
    lon: float
    method: str


class RoadIndex:
    """OSM road ways, findable by route number or street name near a point."""

    def __init__(self, ways: Iterable[dict[str, Any]]) -> None:
        lines: list[BaseGeometry] = []
        self._by_key: dict[str, list[int]] = defaultdict(list)
        for w in ways:
            coords = w.get("coords") or [(p["lat"], p["lon"]) for p in w.get("geometry", [])]
            if len(coords) < 2:
                continue
            tags = w.get("tags", w)
            refs = osm_refs(tags.get("ref", "")) if tags.get("ref") else []
            name = normalise_street(tags["name"]) if tags.get("name") else None
            if not refs and not name:
                continue
            lat = np.array([c[0] for c in coords])
            lon = np.array([c[1] for c in coords])
            x, y = _fwd().transform(lon, lat)
            i = len(lines)
            lines.append(shapely.LineString(np.column_stack([x, y])))
            for r in refs:
                self._by_key[ref_key(r)].append(i)
            if name:
                self._by_key[f"street:{name}"].append(i)
        self._lines = np.array(lines, dtype=object)
        self._tree = shapely.STRtree(self._lines) if lines else None

    def __len__(self) -> int:
        return len(self._lines)

    @classmethod
    def from_jsonl(cls, path: Path) -> RoadIndex:
        with path.open() as fh:
            return cls(json.loads(line) for line in fh if line.strip())

    @classmethod
    def from_overpass_dir(cls, directory: Path) -> RoadIndex:
        seen: set[int] = set()

        def ways() -> Iterable[dict[str, Any]]:
            for f in sorted(directory.glob("*.json")):
                for e in json.loads(f.read_text()).get("elements", []):
                    if e.get("type") == "way" and e["id"] not in seen:
                        seen.add(e["id"])
                        yield e

        return cls(ways())

    def road(self, group: RoadGroup, x: float, y: float, radius_m: float) -> BaseGeometry | None:
        """The named road's geometry within radius_m of (x, y), or None."""
        if self._tree is None:
            return None
        candidates: set[int] = set()
        for want in group.refs:
            for k in lookup_keys(want):
                candidates.update(self._by_key.get(k, ()))
        if group.street:
            candidates.update(self._by_key.get(f"street:{group.street}", ()))
        if not candidates:
            return None
        near = set(self._tree.query(shapely.Point(x, y).buffer(radius_m)).tolist())
        keep = sorted(candidates & near)
        if not keep:
            return None
        return shapely.union_all(self._lines[keep])


def place(
    groups: list[RoadGroup],
    town: tuple[float, float],
    name: str,
    roads: RoadIndex,
    pois: PoiIndex,
) -> Placement | None:
    """Where on its named roads, near its town, the station most likely is."""
    tx, ty = to_xy(*town)
    geoms = [g for g in (roads.road(grp, tx, ty, TOWN_RADIUS_M) for grp in groups) if g is not None]
    if not geoms:
        return None
    tokens = name_tokens(name)
    town_pt = shapely.Point(tx, ty)

    if len(geoms) >= 2:
        crossing = _best_crossing(geoms, town_pt)
        if crossing is not None:
            lat, lon = to_latlon(crossing.x, crossing.y)
            poi = _forecourt_near(pois, lat, lon, CROSSING_POI_M, tokens, allow_unbranded=True)
            if poi:
                return Placement(*poi, "crossing_poi")
            return Placement(lat, lon, "crossing")

    road = geoms[0]
    on_road = _forecourts_on(pois, road, town, tokens)
    if len(on_road) == 1:
        return Placement(*on_road[0], "road_poi")
    nearest = _nearest_on(road, town_pt)
    lat, lon = to_latlon(nearest.x, nearest.y)
    return Placement(lat, lon, "road")


def _nearest_on(geom: BaseGeometry, pt: shapely.Point) -> shapely.Point:
    return shapely.Point(shapely.get_coordinates(shapely.shortest_line(geom, pt))[0])


def _best_crossing(geoms: list[BaseGeometry], town: shapely.Point) -> shapely.Point | None:
    """The crossing of any two named roads that is closest to the town centre."""
    points: list[shapely.Point] = []
    for i in range(len(geoms)):
        for j in range(i + 1, len(geoms)):
            meet = shapely.intersection(geoms[i], geoms[j])
            pts = [p for p in shapely.get_parts(meet) if not p.is_empty]
            if pts:
                # Overlapping stretches (a concurrency the sheet listed with "&")
                # count by their point nearest the town.
                points.extend(_nearest_on(p, town) for p in pts)
                continue
            gap = shapely.shortest_line(geoms[i], geoms[j])
            if gap.length <= NEAR_MISS_M:
                points.append(gap.interpolate(0.5, normalized=True))
    if not points:
        return None
    return min(points, key=town.distance)


def _forecourt_near(
    pois: PoiIndex,
    lat: float,
    lon: float,
    radius_m: float,
    tokens: frozenset[str],
    allow_unbranded: bool,
) -> tuple[float, float] | None:
    near = pois.near(lat, lon, radius_m / 1609.344)
    branded = [p for _, p in near if p.tokens & tokens]
    if branded:
        return branded[0].lat, branded[0].lon
    if allow_unbranded and len(near) == 1:
        return near[0][1].lat, near[0][1].lon
    return None


def _forecourts_on(
    pois: PoiIndex,
    road: BaseGeometry,
    town: tuple[float, float],
    tokens: frozenset[str],
) -> list[tuple[float, float]]:
    """Same-brand forecourts along the road, near the town."""
    if not tokens:
        return []
    hits = []
    for _, p in pois.near(*town, TOWN_RADIUS_M / 1609.344):
        if p.tokens & tokens:
            x, y = to_xy(p.lat, p.lon)
            if road.distance(shapely.Point(x, y)) <= ROAD_POI_M:
                hits.append((p.lat, p.lon))
    return hits

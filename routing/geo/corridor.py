"""Find which stations lie along a route, where, and how far off it.

The search runs in a projected CRS (EPSG:5070, CONUS Albers) with an STRtree over
route *segments*, so a station halfway along a 100-mile straight segment is found
just like one next to a vertex. The projection is only used to find candidates:
all reported distances are then measured on the sphere (haversine), so there is no
lat/lon anisotropy and no Albers scale error, including in Alaska.

A route can pass the same station twice (an out-and-back or a loop). Each pass
becomes its own candidate at its own position.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import numpy as np
import numpy.typing as npt
import shapely
from pyproj import Transformer

EARTH_RADIUS_MI = 3958.7613
METERS_PER_MILE = 1609.344
# Albers scale error is a few percent across CONUS and much larger in Alaska; the
# search radius is inflated by this factor and the exact haversine test decides.
SEARCH_MARGIN = 2.0
SIMPLIFY_TOLERANCE_M = 50.0

FloatArray = npt.NDArray[np.float64]
IntArray = npt.NDArray[np.int64]


@cache
def _to_albers() -> Transformer:
    return Transformer.from_crs("EPSG:4326", "EPSG:5070", always_xy=True)


def haversine_mi(
    lat1: FloatArray, lon1: FloatArray, lat2: FloatArray, lon2: FloatArray
) -> FloatArray:
    p1, p2 = np.radians(lat1), np.radians(lat2)
    dphi = p2 - p1
    dlmb = np.radians(lon2 - lon1)
    h = np.sin(dphi / 2) ** 2 + np.cos(p1) * np.cos(p2) * np.sin(dlmb / 2) ** 2
    return np.asarray(2 * EARTH_RADIUS_MI * np.arcsin(np.sqrt(np.clip(h, 0, 1))), dtype=np.float64)


@dataclass(frozen=True)
class StationPoints:
    """Station locations in the order the caller keeps its station records."""

    lat: FloatArray
    lon: FloatArray
    uncertainty_mi: FloatArray

    def __post_init__(self) -> None:
        x, y = _to_albers().transform(self.lon, self.lat)
        object.__setattr__(self, "_points", shapely.points(np.asarray(x), np.asarray(y)))

    @property
    def points(self) -> npt.NDArray[np.object_]:
        pts: npt.NDArray[np.object_] = self.__dict__["_points"]
        return pts


@dataclass(frozen=True)
class Matches:
    station: IntArray  # index into StationPoints
    position_mi: FloatArray  # along the route
    offroute_mi: FloatArray  # straight-line distance from the route


def match_stations(
    route_lat: FloatArray,
    route_lon: FloatArray,
    stations: StationPoints,
    corridor_mi: float,
    route_mi: float | None = None,
) -> Matches:
    """Return one match per (station, pass of the route within reach).

    A station is within reach if its distance to the route is at most
    corridor_mi + its location uncertainty. Positions are scaled so the route's
    total length equals route_mi (the router's figure) when given.
    """
    empty = Matches(np.empty(0, np.int64), np.empty(0), np.empty(0))
    if len(route_lat) < 2 or len(stations.lat) == 0:
        return empty

    t = _to_albers()
    rx, ry = (np.asarray(a) for a in t.transform(route_lon, route_lat))
    line = shapely.simplify(shapely.linestrings(rx, ry), SIMPLIFY_TOLERANCE_M)
    xy = shapely.get_coordinates(line)
    keep = _vertex_index(rx, ry, xy)
    lat, lon = route_lat[keep], route_lon[keep]
    if len(lat) < 2:
        return empty

    # Miles along the full line, not the simplified one: the simplified line is
    # shorter on curves, and positions must agree with the rest of the trip (ferry
    # spans, detour gates), which measure the full line. A simplified segment k runs
    # from full vertex keep[k] to keep[k + 1].
    full = haversine_mi(route_lat[:-1], route_lon[:-1], route_lat[1:], route_lon[1:])
    full_cum = np.concatenate([[0.0], np.cumsum(full)])
    total = float(full_cum[-1])
    scale = (route_mi / total) if route_mi and total > 0 else 1.0
    cum = full_cum[keep]
    seg_len = np.diff(cum)

    ax, ay, bx, by = xy[:-1, 0], xy[:-1, 1], xy[1:, 0], xy[1:, 1]
    segments = shapely.linestrings(np.stack([np.stack([ax, ay], 1), np.stack([bx, by], 1)], 1))
    tree = shapely.STRtree(np.atleast_1d(segments))

    reach = corridor_mi + stations.uncertainty_mi
    radius_m = float(reach.max()) * METERS_PER_MILE * SEARCH_MARGIN
    s_idx, k_idx = tree.query(stations.points, predicate="dwithin", distance=radius_m)
    if len(s_idx) == 0:
        return empty

    # Foot of the perpendicular in the projected plane, mapped back by interpolation.
    sx = shapely.get_x(stations.points[s_idx])
    sy = shapely.get_y(stations.points[s_idx])
    dx, dy = bx[k_idx] - ax[k_idx], by[k_idx] - ay[k_idx]
    denom = dx * dx + dy * dy
    frac = np.where(
        denom > 0,
        ((sx - ax[k_idx]) * dx + (sy - ay[k_idx]) * dy) / np.where(denom > 0, denom, 1),
        0.0,
    )
    frac = np.clip(frac, 0.0, 1.0)
    flat = lat[k_idx] + frac * (lat[k_idx + 1] - lat[k_idx])
    flon = lon[k_idx] + frac * (lon[k_idx + 1] - lon[k_idx])
    off = haversine_mi(stations.lat[s_idx], stations.lon[s_idx], flat, flon)
    pos = (cum[k_idx] + frac * seg_len[k_idx]) * scale

    ok = off <= reach[s_idx]
    s_idx, pos, off = s_idx[ok], pos[ok], off[ok]
    if len(s_idx) == 0:
        return empty
    return _one_per_pass(s_idx, pos, off, reach)


def _vertex_index(rx: FloatArray, ry: FloatArray, kept_xy: FloatArray) -> IntArray:
    """Indices of the original vertices that survived simplification (in order)."""
    out = np.empty(len(kept_xy), dtype=np.int64)
    j = 0
    for i, (x, y) in enumerate(kept_xy):
        while not (rx[j] == x and ry[j] == y):
            j += 1
        out[i] = j
    return out


def _one_per_pass(s_idx: IntArray, pos: FloatArray, off: FloatArray, reach: FloatArray) -> Matches:
    """Collapse hits on neighbouring segments into one hit per pass of the route.

    Hits for the same station belong to the same pass if they are close together
    along the route (within twice the station's reach plus a mile). Within a
    pass, keep the nearest point.
    """
    order = np.lexsort((pos, s_idx))
    s_idx, pos, off = s_idx[order], pos[order], off[order]
    new_station = np.concatenate([[True], s_idx[1:] != s_idx[:-1]])
    gap = np.concatenate([[np.inf], np.diff(pos)])
    new_pass = new_station | (gap > 2 * reach[s_idx] + 1.0)
    group = np.cumsum(new_pass) - 1
    best = np.full(group[-1] + 1, -1, dtype=np.int64)
    for i in np.argsort(off, kind="stable")[::-1]:
        best[group[i]] = i  # last write = smallest offroute
    return Matches(s_idx[best], pos[best], off[best])

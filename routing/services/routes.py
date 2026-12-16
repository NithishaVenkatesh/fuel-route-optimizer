"""Resolve endpoints and fetch the route with as few provider calls as possible.

Call budget per request:
  * coordinates / ZIP / "City, ST"           -> 0 geocoding calls
  * free-text address                        -> 1 geocoding call each, cached 30 days,
                                                two of them run concurrently
  * route                                    -> 1 directions call, cached 7 days
  * route over the provider's distance cap    -> 2 directions calls (split at an on-road via);
                                                only some Alaska trips (Key West -> Anchorage)
  * an endpoint more than 350 m from a road  -> 1 extra directions call after snapping

Concurrent identical requests share one upstream call (single-flight via an atomic
cache.add lock), and a daily budget stops us before the provider starts refusing.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime

import numpy as np
import numpy.typing as npt
from django.core.cache import BaseCache

from routing.geo.corridor import haversine_mi
from routing.geo.endpoints import FreeText, LocationError, OutsideUSA, Point, in_usa, parse_endpoint
from routing.upstream.ors import OrsClient, PointNotRoutable, Route, Unavailable, Vehicle

from .snap import SnapIndex

GEOCODE_TTL_S = 30 * 24 * 3600
ROUTE_TTL_S = 7 * 24 * 3600
LOCK_TTL_S = 30
# ORS rejects a request whose "approximated route distance" exceeds 6,000 km, and it
# approximates by adding up the great-circle distances between the waypoints
# (RoutingService.calculateTotalDistance), not the road distance. The longest
# great-circle line inside the lower 48 is about 4,600 km (Key West -> Neah Bay), so
# only the longest Alaska trips ever need splitting. 100 km of margin covers the
# earth-radius difference.
SPLIT_ABOVE_GREAT_CIRCLE_MI = 5900 / 1.609344


@dataclass(frozen=True)
class RouteOptions:
    stay_in_us: bool = False  # never cross a national border
    avoid_ferries: bool = False  # never board a ferry
    vehicle: Vehicle = "truck"


class BudgetExhausted(Unavailable):
    """Our own daily cap on provider calls is used up (HTTP 503)."""


@dataclass
class CallLog:
    """What a request cost us upstream; surfaced in the response meta."""

    geocode_calls: int = 0
    directions_calls: int = 0
    matrix_calls: int = 0
    cache_hits: list[str] = field(default_factory=list)

    @property
    def external_calls(self) -> int:
        return self.geocode_calls + self.directions_calls + self.matrix_calls


def _key(*parts: object) -> str:
    raw = "|".join(str(p) for p in parts)
    return "fro:" + hashlib.sha256(raw.encode()).hexdigest()[:32]


@dataclass
class RouteService:
    client: OrsClient
    cache: BaseCache
    snap: SnapIndex
    daily_directions_budget: int = 1900
    daily_geocode_budget: int = 2900
    daily_matrix_budget: int = 450
    wait_for_peer_s: float = 15.0

    def __post_init__(self) -> None:
        # A retried request is a second request as far as the provider's quota goes.
        if isinstance(self.client, OrsClient) and self.client.on_retry is None:
            self.client.on_retry = self._spend_kind

    def _spend_kind(self, kind: str) -> None:
        limits = {
            "directions": self.daily_directions_budget,
            "geocode": self.daily_geocode_budget,
            "matrix": self.daily_matrix_budget,
        }
        self._spend(kind, limits[kind])

    # -- endpoints --------------------------------------------------------
    def resolve_pair(self, start: str, finish: str, log: CallLog) -> tuple[Point, Point]:
        parsed = [parse_endpoint(start), parse_endpoint(finish)]
        pending = [i for i, p in enumerate(parsed) if isinstance(p, FreeText)]
        if len(pending) == 2:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = {i: pool.submit(self._geocode, parsed[i], log) for i in pending}  # type: ignore[arg-type]
                for i, fut in futs.items():
                    parsed[i] = fut.result()
        else:
            for i in pending:
                parsed[i] = self._geocode(parsed[i], log)  # type: ignore[arg-type]
        a, b = parsed
        assert isinstance(a, Point) and isinstance(b, Point)
        return a, b

    def _geocode(self, text: FreeText, log: CallLog) -> Point:
        key = _key("geo", " ".join(text.text.lower().split()))
        hit = self.cache.get(key)
        if hit is not None:
            log.cache_hits.append("geocode")
            return hit  # type: ignore[no-any-return]
        self._spend("geocode", self.daily_geocode_budget)
        log.geocode_calls += 1
        found = self.client.geocode(text.text)
        if found is None:
            raise LocationError(f"could not find {text.text!r}")
        if found.country not in ("USA", "US", "") or not in_usa(found.lat, found.lon):
            raise OutsideUSA(f"{found.label} is not in the United States")
        point = Point(found.lat, found.lon, found.label, "geocoder")
        self.cache.set(key, point, GEOCODE_TTL_S)
        return point

    # -- route ------------------------------------------------------------
    def route(
        self,
        a: Point,
        b: Point,
        log: CallLog,
        stay_in_us: bool = False,
        avoid_ferries: bool = False,
        vehicle: Vehicle = "truck",
    ) -> Route:
        opts = RouteOptions(stay_in_us, avoid_ferries, vehicle)
        # ~100 m grid: nearby inputs share a cache entry. "v2": routes now carry
        # ferry and country spans, so older cached ones are not reused.
        key = _key(
            "route", "v2", round(a.lat, 3), round(a.lon, 3), round(b.lat, 3), round(b.lon, 3),
            opts.stay_in_us, opts.avoid_ferries, opts.vehicle,
        )  # fmt: skip
        cached = self.cache.get(key)
        if cached is not None:
            log.cache_hits.append("route")
            return cached  # type: ignore[no-any-return]
        return self._single_flight(key, lambda: self._fetch_route(a, b, log, opts), log)

    def _single_flight(self, key: str, fetch: Callable[[], Route], log: CallLog) -> Route:
        lock = key + ":lock"
        if self.cache.add(lock, 1, LOCK_TTL_S):
            try:
                result = fetch()
                self.cache.set(key, result, ROUTE_TTL_S)
                return result
            finally:
                self.cache.delete(lock)
        # Someone else is fetching the same route: wait for their result.
        deadline = time.monotonic() + self.wait_for_peer_s
        while time.monotonic() < deadline:
            time.sleep(0.05)
            hit = self.cache.get(key)
            if hit is not None:
                log.cache_hits.append("route")
                return hit  # type: ignore[no-any-return]
            if self.cache.get(lock) is None:  # peer failed; try ourselves
                return self._single_flight(key, fetch, log)
        raise Unavailable("timed out waiting for a concurrent identical request")

    def _fetch_route(
        self, a: Point, b: Point, log: CallLog, opts: RouteOptions | None = None
    ) -> Route:
        opts = opts or RouteOptions()
        pts = [(a.lat, a.lon), (b.lat, b.lon)]
        gc = float(
            haversine_mi(
                np.array([a.lat]), np.array([a.lon]), np.array([b.lat]), np.array([b.lon])
            )[0]
        )
        if gc > SPLIT_ABOVE_GREAT_CIRCLE_MI:
            mid = self.snap.nearest((a.lat + b.lat) / 2, (a.lon + b.lon) / 2, max_mi=300)
            if mid is not None:
                first = self._directions([pts[0], mid], log, opts)
                second = self._directions([mid, pts[1]], log, opts)
                return _stitch(first, second)
        return self._directions(pts, log, opts)

    def _directions(
        self, pts: list[tuple[float, float]], log: CallLog, opts: RouteOptions | None = None
    ) -> Route:
        opts = opts or RouteOptions()
        try:
            return self._call_directions(pts, log, opts)
        except PointNotRoutable as exc:
            i = min(max(exc.index, 0), len(pts) - 1)
            snapped = self.snap.nearest(*pts[i])
            if snapped is None:
                raise
            (lat0, lon0), (lat1, lon1) = pts[i], snapped
            moved = float(
                haversine_mi(np.array(lat0), np.array(lon0), np.array(lat1), np.array(lon1))
            )
            pts = list(pts)
            pts[i] = snapped
            route = self._call_directions(pts, log, opts)
            # Kept on the Route so a cached copy carries the same warning.
            which = "start" if i == 0 else "finish" if i == len(pts) - 1 else f"point {i}"
            note = (
                f"no road within 350 m of the {which}; routed from the nearest "
                f"on-road point {moved:.1f} mi away"
            )
            return replace(route, warnings=[*route.warnings, note])

    def _call_directions(
        self, pts: list[tuple[float, float]], log: CallLog, opts: RouteOptions | None = None
    ) -> Route:
        opts = opts or RouteOptions()
        self._spend("directions", self.daily_directions_budget)
        log.directions_calls += 1
        return self.client.route(
            pts,
            avoid_borders=opts.stay_in_us,
            avoid_ferries=opts.avoid_ferries,
            vehicle=opts.vehicle,
        )

    # -- road detours -----------------------------------------------------
    def road_detours(
        self,
        route: Route,
        stations: list[DetourQuery],
        log: CallLog,
        vehicle: Vehicle = "truck",
    ) -> list[float | None]:
        """Measured extra road miles for each station: out, and back onto the route.

        For a station S at route mile p, with route points A and B either side,
        detour = road(A->S) + road(S->B) - road(A->B). A and B sit far enough out
        (3 mi + 1.5x the off-route distance) that the best way to S leaves the
        route after A and rejoins before B. One matrix call covers up to
        MATRIX_STATIONS stations: sources A+S, destinations S+B, so (2n)^2 cells.
        Results are cached per station and stretch of road. None = not routable.
        """
        if len(stations) > MATRIX_STATIONS:
            raise ValueError(f"at most {MATRIX_STATIONS} stations per matrix call")
        cum = route_miles(route)
        keys, gates = [], []
        for q in stations:
            reach = 3.0 + 1.5 * q.offroute_mi
            a = point_at(route, cum, q.position_mi - reach)
            b = point_at(route, cum, q.position_mi + reach)
            gates.append((a, b))
            keys.append(_key("detour", vehicle, round(q.lat, 5), round(q.lon, 5), *_r3(a), *_r3(b)))
        found = self.cache.get_many(keys)
        todo = [i for i, k in enumerate(keys) if k not in found]
        if todo:
            n = len(todo)
            pts = (
                [gates[i][0] for i in todo]
                + [(stations[i].lat, stations[i].lon) for i in todo]
                + [gates[i][1] for i in todo]
            )
            self._spend("matrix", self.daily_matrix_budget)
            log.matrix_calls += 1
            m = self.client.matrix(pts, list(range(2 * n)), list(range(n, 3 * n)), vehicle)
            fresh: dict[str, float | None] = {}
            for t, i in enumerate(todo):
                a_s, s_b, a_b = m[t][t], m[n + t][n + t], m[t][n + t]
                detour = None if None in (a_s, s_b, a_b) else max(0.0, a_s + s_b - a_b)  # type: ignore[operator]
                fresh[keys[i]] = detour
            self.cache.set_many(fresh, ROUTE_TTL_S)
            found.update(fresh)
        else:
            log.cache_hits.append("detours")
        return [found[k] for k in keys]

    # -- budget -----------------------------------------------------------
    def _spend(self, kind: str, limit: int) -> None:
        day = datetime.now(UTC).strftime("%Y%m%d")
        key = f"fro:budget:{kind}:{day}"
        self.cache.add(key, 0, 2 * 24 * 3600)
        try:
            used = self.cache.incr(key)
        except ValueError:  # evicted between add and incr
            self.cache.set(key, 1, 2 * 24 * 3600)
            used = 1
        if used > limit:
            raise BudgetExhausted(f"daily {kind} budget of {limit} calls is used up")


MATRIX_STATIONS = 29  # (2 x 29)^2 = 3,364 cells, under the free tier's 3,500


@dataclass(frozen=True, slots=True)
class DetourQuery:
    position_mi: float  # along the route
    offroute_mi: float  # straight line
    lat: float
    lon: float


def route_miles(route: Route) -> npt.NDArray[np.float64]:
    """Cumulative miles at each vertex, scaled to the provider's road length."""
    seg = haversine_mi(route.lat[:-1], route.lon[:-1], route.lat[1:], route.lon[1:])
    total = float(seg.sum())
    scale = route.distance_mi / total if total > 0 else 1.0
    return np.concatenate([[0.0], np.cumsum(seg)]) * scale


def point_at(route: Route, cum: npt.NDArray[np.float64], mi: float) -> tuple[float, float]:
    """(lat, lon) on the route polyline at a given mile, clamped to its ends."""
    mi = min(max(mi, 0.0), float(cum[-1]))
    i = int(np.clip(np.searchsorted(cum, mi, side="right") - 1, 0, len(cum) - 2))
    span = float(cum[i + 1] - cum[i])
    f = (mi - float(cum[i])) / span if span > 0 else 0.0
    lat = float(route.lat[i] + f * (route.lat[i + 1] - route.lat[i]))
    lon = float(route.lon[i] + f * (route.lon[i + 1] - route.lon[i]))
    return lat, lon


def _r3(p: tuple[float, float]) -> tuple[float, float]:
    return round(p[0], 3), round(p[1], 3)


def _stitch(first: Route, second: Route) -> Route:
    shift = len(first.lat) - 1  # the second half's first vertex is the first's last
    return Route(
        lat=np.concatenate([first.lat, second.lat[1:]]),
        lon=np.concatenate([first.lon, second.lon[1:]]),
        distance_mi=first.distance_mi + second.distance_mi,
        duration_s=first.duration_s + second.duration_s,
        warnings=[*first.warnings, *second.warnings],
        ferries=(*first.ferries, *((a + shift, b + shift) for a, b in second.ferries)),
        abroad=(*first.abroad, *((a + shift, b + shift, c) for a, b, c in second.abroad)),
        ferry_mi=first.ferry_mi + second.ferry_mi,
    )

"""Resolve endpoints and fetch the route with as few provider calls as possible.

Call budget per request:
  * coordinates / ZIP / "City, ST"           -> 0 geocoding calls
  * free-text address                        -> 1 geocoding call each, cached 30 days,
                                                two of them run concurrently
  * route                                    -> 1 directions call, cached 7 days
  * route longer than the provider's cap     -> 2 directions calls (split at an on-road via)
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
from django.core.cache import BaseCache

from routing.geo.corridor import haversine_mi
from routing.geo.endpoints import FreeText, LocationError, OutsideUSA, Point, in_usa, parse_endpoint
from routing.upstream.ors import OrsClient, PointNotRoutable, Route, Unavailable

from .snap import SnapIndex

GEOCODE_TTL_S = 30 * 24 * 3600
ROUTE_TTL_S = 7 * 24 * 3600
LOCK_TTL_S = 30
# ORS rejects routes whose *approximated* length exceeds 6,000 km. Road distance is
# rarely more than 1.3x great-circle in the US; split well before the limit.
SPLIT_ABOVE_GREAT_CIRCLE_MI = 5500 / 1.609344 / 1.3


class BudgetExhausted(Unavailable):
    """Our own daily cap on provider calls is used up (HTTP 503)."""


@dataclass
class CallLog:
    """What a request cost us upstream; surfaced in the response meta."""

    geocode_calls: int = 0
    directions_calls: int = 0
    cache_hits: list[str] = field(default_factory=list)

    @property
    def external_calls(self) -> int:
        return self.geocode_calls + self.directions_calls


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
    wait_for_peer_s: float = 15.0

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
    def route(self, a: Point, b: Point, log: CallLog) -> Route:
        # ~100 m grid: nearby inputs share a cache entry.
        key = _key("route", round(a.lat, 3), round(a.lon, 3), round(b.lat, 3), round(b.lon, 3))
        cached = self.cache.get(key)
        if cached is not None:
            log.cache_hits.append("route")
            return cached  # type: ignore[no-any-return]
        return self._single_flight(key, lambda: self._fetch_route(a, b, log), log)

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

    def _fetch_route(self, a: Point, b: Point, log: CallLog) -> Route:
        pts = [(a.lat, a.lon), (b.lat, b.lon)]
        gc = float(
            haversine_mi(
                np.array([a.lat]), np.array([a.lon]), np.array([b.lat]), np.array([b.lon])
            )[0]
        )
        if gc > SPLIT_ABOVE_GREAT_CIRCLE_MI:
            mid = self.snap.nearest((a.lat + b.lat) / 2, (a.lon + b.lon) / 2, max_mi=300)
            if mid is not None:
                first = self._directions([pts[0], mid], log)
                second = self._directions([mid, pts[1]], log)
                return _stitch(first, second)
        return self._directions(pts, log)

    def _directions(self, pts: list[tuple[float, float]], log: CallLog) -> Route:
        try:
            return self._call_directions(pts, log)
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
            route = self._call_directions(pts, log)
            # Kept on the Route so a cached copy carries the same warning.
            which = "start" if i == 0 else "finish" if i == len(pts) - 1 else f"point {i}"
            note = (
                f"no road within 350 m of the {which}; routed from the nearest "
                f"on-road point {moved:.1f} mi away"
            )
            return replace(route, warnings=[*route.warnings, note])

    def _call_directions(self, pts: list[tuple[float, float]], log: CallLog) -> Route:
        self._spend("directions", self.daily_directions_budget)
        log.directions_calls += 1
        return self.client.route(pts)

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


def _stitch(first: Route, second: Route) -> Route:
    return Route(
        lat=np.concatenate([first.lat, second.lat[1:]]),
        lon=np.concatenate([first.lon, second.lon[1:]]),
        distance_mi=first.distance_mi + second.distance_mi,
        duration_s=first.duration_s + second.duration_s,
        warnings=[*first.warnings, *second.warnings],
    )

import threading
import time
from datetime import UTC, datetime

import numpy as np
import pytest
from django.core.cache.backends.locmem import LocMemCache

from routing.geo.endpoints import LocationError, OutsideUSA, Point
from routing.services.routes import (
    MATRIX_STATIONS,
    BudgetExhausted,
    CallLog,
    DetourQuery,
    RouteService,
)
from routing.services.snap import SnapIndex
from routing.upstream.ors import GeocodeHit, PointNotRoutable, Route


class FakeOrs:
    def __init__(self, geocodes=None, unroutable=(), delay=0.0):
        self.geocodes = geocodes or {}
        self.unroutable = set(unroutable)
        self.delay = delay
        self.route_calls: list[list[tuple[float, float]]] = []
        self.avoid_borders: list[bool] = []
        self.vehicles: list[str] = []
        self.geocode_calls: list[str] = []
        self._lock = threading.Lock()

    def route(self, pts, avoid_borders=False, avoid_ferries=False, vehicle="truck"):
        with self._lock:
            self.route_calls.append(list(pts))
            self.avoid_borders.append(avoid_borders)
            self.vehicles.append(vehicle)
        time.sleep(self.delay)
        for i, p in enumerate(pts):
            if p in self.unroutable:
                raise PointNotRoutable(i, "no road")
        lat = np.linspace(pts[0][0], pts[-1][0], 5)
        lon = np.linspace(pts[0][1], pts[-1][1], 5)
        return Route(lat, lon, distance_mi=100.0, duration_s=3600.0)

    def geocode(self, text):
        self.geocode_calls.append(text)
        time.sleep(self.delay)
        return self.geocodes.get(text)


@pytest.fixture
def cache():
    c = LocMemCache(f"t{time.monotonic_ns()}", {})
    yield c
    c.clear()


def service(client, cache, snap=None, **kw):
    snap = snap or SnapIndex(np.array([39.0, 40.0]), np.array([-95.0, -90.0]))
    return RouteService(client=client, cache=cache, snap=snap, **kw)


CHI, IND = Point(41.8781, -87.6298, "chi", "coords"), Point(39.7684, -86.1581, "ind", "coords")


def test_structured_inputs_make_zero_geocode_calls(cache):
    ors = FakeOrs()
    log = CallLog()
    a, b = service(ors, cache).resolve_pair("Chicago, IL", "46204", log)
    assert log.geocode_calls == 0 and ors.geocode_calls == []
    assert a.source == "place" and b.source == "zip"


def test_free_text_is_geocoded_once_then_cached(cache):
    ors = FakeOrs({"1600 Pennsylvania Ave": GeocodeHit(38.8975, -77.0365, "White House", "USA")})
    svc = service(ors, cache)
    log = CallLog()
    svc.resolve_pair("1600 Pennsylvania Ave", "Chicago, IL", log)
    assert log.geocode_calls == 1
    log2 = CallLog()
    svc.resolve_pair("1600  pennsylvania ave", "Chicago, IL", log2)  # normalised key
    assert log2.geocode_calls == 0 and "geocode" in log2.cache_hits


def test_two_free_text_inputs_geocode_concurrently(cache):
    ors = FakeOrs(
        {"a st": GeocodeHit(40.0, -90.0, "A", "USA"), "b st": GeocodeHit(41.0, -91.0, "B", "USA")},
        delay=0.3,
    )
    t = time.monotonic()
    service(ors, cache).resolve_pair("a st", "b st", CallLog())
    assert time.monotonic() - t < 0.55  # ~one round trip, not two


def test_geocoder_result_outside_usa_rejected(cache):
    ors = FakeOrs({"toronto": GeocodeHit(43.65, -79.38, "Toronto, ON, Canada", "CAN")})
    with pytest.raises(OutsideUSA):
        service(ors, cache).resolve_pair("toronto", "Chicago, IL", CallLog())


def test_geocoder_no_result(cache):
    with pytest.raises(LocationError):
        service(FakeOrs(), cache).resolve_pair("qqq zzz", "Chicago, IL", CallLog())


def test_route_is_one_call_then_cached(cache):
    ors = FakeOrs()
    svc = service(ors, cache)
    log = CallLog()
    svc.route(CHI, IND, log)
    assert log.directions_calls == 1
    log2 = CallLog()
    svc.route(Point(41.87812, -87.62983, "near", "coords"), IND, log2)  # same ~100 m cell
    assert log2.directions_calls == 0 and log2.cache_hits == ["route"]
    assert len(ors.route_calls) == 1


def test_concurrent_identical_requests_share_one_upstream_call(cache):
    ors = FakeOrs(delay=0.3)
    svc = service(ors, cache)
    results = []

    def go():
        results.append(svc.route(CHI, IND, CallLog()))

    threads = [threading.Thread(target=go) for _ in range(8)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    assert len(results) == 8
    assert len(ors.route_calls) == 1


def test_long_route_is_split_at_an_on_road_point(cache):
    ors = FakeOrs()
    snap = SnapIndex(np.array([45.0]), np.array([-115.0]))
    key_west, anchorage = (
        Point(24.555, -81.78, "kw", "coords"),
        Point(61.2181, -149.9, "anc", "coords"),
    )
    log = CallLog()
    r = service(ors, cache, snap=snap).route(key_west, anchorage, log)
    assert log.directions_calls == 2
    assert ors.route_calls[0][-1] == ors.route_calls[1][0] == (45.0, -115.0)
    assert r.distance_mi == 200.0
    assert len(r.lat) == 9  # junction vertex not duplicated


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ((47.61, -122.33), (25.77, -80.19)),  # Seattle -> Miami
        ((24.55, -81.78), (48.37, -124.62)),  # Key West -> Neah Bay, the longest line in CONUS
        ((44.80, -68.78), (64.84, -147.72)),  # Bangor -> Fairbanks
    ],
)
def test_routes_under_the_providers_straight_line_cap_are_one_call(cache, a, b):
    # ORS caps the sum of great-circle distances between waypoints at 6,000 km.
    log = CallLog()
    service(FakeOrs(), cache).route(Point(*a, "a", "coords"), Point(*b, "b", "coords"), log)
    assert log.directions_calls == 1


def test_unroutable_endpoint_is_snapped_and_retried_once(cache):
    lake = (43.5, -87.0)
    ors = FakeOrs(unroutable={lake})
    snap = SnapIndex(np.array([43.45]), np.array([-87.2]))
    log = CallLog()
    svc = service(ors, cache, snap=snap)
    route = svc.route(Point(*lake, "lake", "coords"), IND, log)
    assert log.directions_calls == 2
    assert ors.route_calls[1][0] == (43.45, -87.2)
    assert any("start" in w and "mi away" in w for w in route.warnings)
    # The cached copy says the same thing.
    again = svc.route(Point(*lake, "lake", "coords"), IND, CallLog())
    assert again.warnings == route.warnings


def test_unroutable_with_nothing_nearby_propagates(cache):
    lake = (43.5, -87.0)
    ors = FakeOrs(unroutable={lake})
    snap = SnapIndex(np.array([30.0]), np.array([-100.0]))
    with pytest.raises(PointNotRoutable):
        service(ors, cache, snap=snap).route(Point(*lake, "lake", "coords"), IND, CallLog())


def test_budget_stops_calls_before_the_provider_does(cache):
    ors = FakeOrs()
    svc = service(ors, cache, daily_directions_budget=2)
    svc.route(CHI, IND, CallLog())
    svc.route(IND, CHI, CallLog())
    with pytest.raises(BudgetExhausted):
        svc.route(Point(40, -90, "x", "coords"), IND, CallLog())
    assert len(ors.route_calls) == 2


def test_snap_keeps_junctions_and_forecourts_however_uncertain_the_station():
    lat, lon = np.array([40.0, 40.1, 40.2, 40.3]), np.array([-90.0, -90.0, -90.0, -90.0])
    methods = ["exit", "crossing", "override", "override"]
    snap = SnapIndex.on_road(lat, lon, methods, np.array([3.2, 3.8, 0.1, 3.0]))
    assert list(snap.lat) == [40.0, 40.1, 40.2]  # the imprecise override is dropped


def test_snap_skips_town_centre_stations_and_the_failing_point_itself():
    # Casper, WY: a town-centre station sits exactly on the point that failed.
    lat = np.array([42.86663, 42.8501, 42.9])
    lon = np.array([-106.31308, -106.3252, -106.0])
    snap = SnapIndex.on_road(lat, lon, ["town", "exit_poi", "exit"], np.array([7.8, 0.2, 3.2]))
    assert snap.nearest(42.86663, -106.31308) == (42.8501, -106.3252)
    # A precise station within the provider's 350 m radius would fail the same way.
    near = SnapIndex(np.array([42.8667, 42.8501]), np.array([-106.3131, -106.3252]))
    assert near.nearest(42.86663, -106.31308) == (42.8501, -106.3252)


# -- road detours ---------------------------------------------------------------


class MatrixOrs(FakeOrs):
    """Road along lon -90; road distance = |dlat| * 69 + 0.2 mi access at a station."""

    def __init__(self, unroutable_station=None, **kw):
        super().__init__(**kw)
        self.matrix_calls = 0
        self.unroutable_station = unroutable_station

    def matrix(self, pts, sources, destinations, vehicle="truck"):
        self.matrix_calls += 1

        def d(p, q):
            if self.unroutable_station in (p, q):
                return None
            access = (p[1] != -90.0) * 0.2 + (q[1] != -90.0) * 0.2
            return abs(p[0] - q[0]) * 69.0 + access

        return [[d(pts[i], pts[j]) for j in destinations] for i in sources]


def straight_route():
    lat = np.linspace(40.0, 41.0, 50)
    return Route(lat, np.full(50, -90.0), distance_mi=69.0, duration_s=3600.0)


def test_road_detours_measure_and_cache(cache):
    ors = MatrixOrs()
    svc = service(ors, cache)
    q = [DetourQuery(34.5, 0.05, 40.5, -89.999), DetourQuery(10.0, 0.05, 40.145, -89.999)]
    log = CallLog()
    out = svc.road_detours(straight_route(), q, log)
    assert out == pytest.approx([0.4, 0.4], abs=0.01)  # 0.2 access each way
    assert (log.matrix_calls, log.external_calls) == (1, 1)
    again = CallLog()
    assert svc.road_detours(straight_route(), q, again) == out
    assert again.matrix_calls == 0 and "detours" in again.cache_hits
    assert ors.matrix_calls == 1


def test_unroutable_station_is_none_not_zero(cache):
    station = (40.5, -89.999)
    out = service(MatrixOrs(unroutable_station=station), cache).road_detours(
        straight_route(), [DetourQuery(34.5, 0.05, *station)], CallLog()
    )
    assert out == [None]


def test_road_detours_respect_the_daily_budget(cache):
    svc = service(MatrixOrs(), cache, daily_matrix_budget=1)
    svc.road_detours(straight_route(), [DetourQuery(34.5, 0.05, 40.5, -89.999)], CallLog())
    with pytest.raises(BudgetExhausted):
        svc.road_detours(straight_route(), [DetourQuery(20.0, 0.05, 40.29, -89.999)], CallLog())


def test_too_many_stations_for_one_call_is_refused(cache):
    q = [DetourQuery(1.0 + i, 0.05, 40.0 + i / 100, -89.999) for i in range(MATRIX_STATIONS + 1)]
    with pytest.raises(ValueError):
        service(MatrixOrs(), cache).road_detours(straight_route(), q, CallLog())


def test_stay_in_us_reaches_the_provider_and_is_cached_separately(cache):
    ors = FakeOrs()
    svc = service(ors, cache)
    svc.route(CHI, IND, CallLog())
    svc.route(CHI, IND, CallLog(), stay_in_us=True)
    svc.route(CHI, IND, CallLog(), stay_in_us=True)  # cached
    assert ors.avoid_borders == [False, True]


def test_each_vehicle_gets_its_own_route(cache):
    ors = FakeOrs()
    svc = service(ors, cache)
    svc.route(CHI, IND, CallLog())
    svc.route(CHI, IND, CallLog(), vehicle="car")
    svc.route(CHI, IND, CallLog(), vehicle="car")  # cached
    assert ors.vehicles == ["truck", "car"]


def test_a_peer_that_fails_mid_flight_hands_the_fetch_back(cache):
    # Another worker holds the lock, then dies without writing a route: the waiter
    # notices the lock is gone and fetches the route itself.
    ors = FakeOrs()
    svc = service(ors, cache)
    key = "fro:peer"
    cache.add(key + ":lock", 1, 30)
    threading.Timer(0.2, cache.delete, args=[key + ":lock"]).start()
    route = svc._single_flight(key, lambda: ors.route([(1.0, 2.0), (3.0, 4.0)]), CallLog())
    assert len(ors.route_calls) == 1 and route.distance_mi == 100.0


def test_budget_counter_evicted_between_add_and_incr_counts_from_one(cache):
    class Forgetful(LocMemCache):
        def incr(self, key, delta=1, version=None):
            raise ValueError("key evicted")

    forgetful = Forgetful(f"f{time.monotonic_ns()}", {})
    service(FakeOrs(), forgetful)._spend("directions", 1)  # the day's first call: allowed
    day = datetime.now(UTC).strftime("%Y%m%d")
    assert forgetful.get(f"fro:budget:directions:{day}") == 1

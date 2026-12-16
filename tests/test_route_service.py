import threading
import time

import numpy as np
import pytest
from django.core.cache.backends.locmem import LocMemCache

from routing.geo.endpoints import LocationError, OutsideUSA, Point
from routing.services.routes import BudgetExhausted, CallLog, RouteService
from routing.services.snap import SnapIndex
from routing.upstream.ors import GeocodeHit, PointNotRoutable, Route


class FakeOrs:
    def __init__(self, geocodes=None, unroutable=(), delay=0.0):
        self.geocodes = geocodes or {}
        self.unroutable = set(unroutable)
        self.delay = delay
        self.route_calls: list[list[tuple[float, float]]] = []
        self.geocode_calls: list[str] = []
        self._lock = threading.Lock()

    def route(self, pts):
        with self._lock:
            self.route_calls.append(list(pts))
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


def test_snap_skips_town_centre_stations_and_the_failing_point_itself():
    # Casper, WY: a town-centre station sits exactly on the point that failed.
    lat = np.array([42.86663, 42.8501, 42.9])
    lon = np.array([-106.31308, -106.3252, -106.0])
    unc = np.array([10.0, 0.1, 0.5])
    snap = SnapIndex.on_road(lat, lon, unc)
    assert snap.nearest(42.86663, -106.31308) == (42.8501, -106.3252)
    # A precise station within the provider's 350 m radius would fail the same way.
    near = SnapIndex(np.array([42.8667, 42.8501]), np.array([-106.3131, -106.3252]))
    assert near.nearest(42.86663, -106.31308) == (42.8501, -106.3252)

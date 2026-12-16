import csv
from decimal import Decimal

import numpy as np
import pytest
from django.core.cache.backends.locmem import LocMemCache
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from routing import wiring
from routing.data.stations import COLUMNS, StationStore
from routing.geo.detour import estimate_detour_mi
from routing.services.planner import Planner, Vehicle
from routing.services.routes import RouteService
from routing.services.snap import SnapIndex
from routing.upstream import polyline, polyline_encode
from routing.upstream.ors import NoRoute, Route, Unavailable

# A straight north-south "interstate" along lon -90 from 35N to 45N (~690 mi).
LAT0, LAT1, LON = 35.0, 45.0, -90.0
MI_PER_DEG = 69.09


def station_rows():
    rows = []
    for i, (lat, price, name) in enumerate(
        [
            (35.0, 4.00, "ORIGIN FUEL"),
            (36.5, 3.00, "CHEAP JOE'S"),
            (38.0, 3.80, "MIDWAY"),
            (40.5, 3.20, "<script>alert(1)</script>"),
            (43.0, 3.90, "NORTH STAR"),
        ]
    ):
        rows.append(
            dict(
                opis_id=100 + i, name=name, address="I-99, EXIT 1", city="Town", state="IL",
                country="US", price=price, price_min=price, price_max=price, n_quotes=1,
                lat=lat, lon=LON + 0.001, method="exit", uncertainty_mi=0.5,
            )
        )  # fmt: skip
    return rows


@pytest.fixture
def store(tmp_path):
    path = tmp_path / "stations.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(station_rows())
    return StationStore.from_csv(path)


class StraightRoad:
    def __init__(self, fail=None):
        self.fail = fail
        self.calls = 0

    def route(self, pts):
        self.calls += 1
        if self.fail:
            raise self.fail
        (a_lat, _a_lon), (b_lat, _b_lon) = pts[0], pts[-1]
        lat = np.linspace(a_lat, b_lat, 200)
        lon = np.full(200, LON)
        return Route(lat, lon, distance_mi=abs(b_lat - a_lat) * MI_PER_DEG, duration_s=36000.0)

    def geocode(self, text):
        return None


@pytest.fixture
def make_planner(store, monkeypatch):
    def build(fail=None):
        ors = StraightRoad(fail)
        cache = LocMemCache("api-tests", {})
        cache.clear()
        p = Planner(
            routes=RouteService(client=ors, cache=cache, snap=SnapIndex(store.lat, store.lon)),
            stations=store,
            vehicle=Vehicle(500, 10),
        )
        monkeypatch.setattr(wiring, "planner", lambda: p)
        return ors

    return build


START, FINISH = f"{LAT0},{LON}", f"{LAT1},{LON}"


def get(client, **params):
    return client.get("/api/v1/route", params)


def test_happy_path_contract(client, make_planner):
    make_planner()
    r = get(client, start=START, finish=FINISH, start_fuel=0)
    assert r.status_code == 200, r.content
    body = r.json()
    assert body["distance_mi"] == pytest.approx(690.9, abs=0.5)
    stops = body["fuel_stops"]
    assert [s["name"] for s in stops][:2] == ["ORIGIN FUEL", "CHEAP JOE'S"]
    fuel = body["fuel"]
    assert Decimal(fuel["purchased_cost"]) == sum(Decimal(s["cost"]) for s in stops)
    assert Decimal(fuel["total_cost"]) == Decimal(fuel["purchased_cost"]) + Decimal(
        fuel["starting_fuel_value"]
    )
    # "Empty" = on reserve: the calibrated detour to a station at the 3 mi corridor
    # edge (6.698 mi) = 0.670 gal, valued at the $4.00 origin price.
    assert float(estimate_detour_mi(3.0)) == pytest.approx(6.698)
    assert fuel["starting_fuel_used_gallons"] == "0.670"
    assert fuel["starting_fuel_value"] == "2.68"
    lat, _lon = polyline.decode(body["route"]["polyline"])
    assert lat[0] == pytest.approx(LAT0) and lat[-1] == pytest.approx(LAT1)
    assert body["meta"]["external_calls"] == 1
    assert set(body["meta"]["timings_ms"]) >= {"route", "match", "optimise", "total"}


def test_cheapest_reachable_plan_is_chosen(client, make_planner):
    make_planner()
    stops = get(client, start=START, finish=FINISH, start_fuel=0).json()["fuel_stops"]
    by_name = {s["name"]: Decimal(s["gallons"]) for s in stops}
    origin, cheap = (
        next(s for s in stops if s["name"] == n) for n in ("ORIGIN FUEL", "CHEAP JOE'S")
    )
    # Buy just enough at the pricey origin to reach the cheap station. From a tank
    # holding only the reserve: drive to the origin pump and back onto the route
    # (its whole detour), on to the cheap station's mile, then out to its pump
    # (half its detour). Rounding of the reported miles allows ~0.01 gal.
    need_mi = (
        cheap["mile_marker"]
        + origin["detour_mi"]
        + cheap["detour_mi"] / 2
        - float(estimate_detour_mi(3.0))
    )
    assert float(by_name["ORIGIN FUEL"]) == pytest.approx(need_mi / 10, abs=0.01)
    assert "MIDWAY" not in by_name


def test_full_tank_default_and_cost_counts_only_fuel_burned(client, make_planner):
    make_planner()
    body = get(client, start=START, finish=f"{LAT0 + 2},{LON}").json()  # ~138 mi trip
    assert body["fuel_stops"] == []
    fuel = body["fuel"]
    assert Decimal(fuel["starting_fuel_used_gallons"]) == pytest.approx(
        Decimal("13.8"), abs=Decimal("0.1")
    )
    assert Decimal(fuel["arrival_fuel_gallons"]) == pytest.approx(
        Decimal("36.2"), abs=Decimal("0.1")
    )
    # Valued at the cheapest station within 25 mi of the origin ($4.00).
    assert Decimal(fuel["total_cost"]) == pytest.approx(Decimal("55.27"), abs=Decimal("0.5"))


def test_start_fuel_in_gallons(client, make_planner):
    make_planner()
    a = get(client, start=START, finish=FINISH, start_fuel=0.5).json()
    b = get(client, start=START, finish=FINISH, start_fuel_gal=25).json()
    assert a["fuel"] == b["fuel"]


def test_post_body_works(client, make_planner):
    make_planner()
    r = client.post(
        "/api/v1/route", {"start": START, "finish": FINISH}, content_type="application/json"
    )
    assert r.status_code == 200


def test_repeat_request_makes_no_external_call(client, make_planner):
    ors = make_planner()
    get(client, start=START, finish=FINISH)
    again = get(client, start=START, finish=FINISH).json()
    assert again["meta"]["external_calls"] == 0
    assert ors.calls == 1


@pytest.mark.parametrize(
    "params",
    [
        {"finish": FINISH},
        {"start": START},
        {"start": START, "finish": FINISH, "start_fuel": 1.5},
        {"start": START, "finish": FINISH, "start_fuel": 0.5, "start_fuel_gal": 10},
        {"start": START, "finish": FINISH, "max_stops": -1},
        {"start": START, "finish": FINISH, "corridor_mi": 100},
        {"start": START, "finish": FINISH, "stop_penalty_usd": -1},
        {"start": START, "finish": FINISH, "format": "xml"},
        {"start": "91,0", "finish": FINISH},
    ],
)
def test_bad_requests_are_400(client, make_planner, params):
    make_planner()
    r = get(client, **params)
    assert r.status_code == 400
    assert "error" in r.json()


def test_outside_usa_is_422(client, make_planner):
    make_planner()
    r = get(client, start="43.6532,-79.3832", finish=FINISH)
    assert r.status_code == 422 and r.json()["error"]["code"] == "outside_usa"


def test_unfillable_gap_is_422_with_location(client, make_planner):
    make_planner()
    # Start empty at 41N: the next station is at 43N, ~138 mi away, far past the reserve.
    r = get(client, start="41.0,-90.0", finish=FINISH, start_fuel=0)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "no_fuel_in_range"
    assert err["gap_start_mi"] == 0
    assert err["gap_end_mi"] == pytest.approx(138, abs=2)


def test_no_drivable_route_is_422(client, make_planner):
    make_planner(fail=NoRoute("no road to Hawaii"))
    r = get(client, start="21.3069,-157.8583", finish=FINISH)
    assert r.status_code == 422 and r.json()["error"]["code"] == "no_drivable_route"


def test_provider_down_is_503(client, make_planner):
    make_planner(fail=Unavailable("down"))
    r = get(client, start=START, finish=FINISH)
    assert r.status_code == 503


def test_html_map_renders_and_escapes_station_names(client, make_planner):
    make_planner()
    r = get(client, start=START, finish=FINISH, start_fuel=0, format="html")
    assert r.status_code == 200
    html = r.content.decode()
    assert "leaflet" in html and "trip-data" in html
    assert "<script>alert(1)</script>" not in html


def test_polyline_roundtrip():
    lat = np.array([38.5, 40.7, 43.252])
    lon = np.array([-120.2, -120.95, -126.453])
    assert polyline_encode.encode(lat, lon) == "_p~iF~ps|U_ulLnnqC_mqNvxq`@"
    la, lo = polyline.decode(polyline_encode.encode(lat, lon))
    assert la.tolist() == pytest.approx(lat.tolist()) and lo.tolist() == pytest.approx(lon.tolist())


@settings(
    max_examples=150, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(
    st.text(max_size=60),
    st.text(max_size=60),
    st.sampled_from(["", "0", "0.3", "abc", "-1", "1e9"]),
)
def test_no_input_causes_a_500(client, make_planner, start, finish, fuel):
    make_planner()
    params = {"start": start, "finish": finish}
    if fuel:
        params["start_fuel"] = fuel
    r = get(client, **params)
    assert r.status_code in (200, 400, 422, 503)


def test_stop_cap_too_low_says_how_many_are_needed(client, make_planner):
    make_planner()
    r = get(client, start=START, finish=FINISH, start_fuel=0, max_stops=1)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "max_stops_too_low"
    assert err["min_stops_needed"] == 2
    ok = get(client, start=START, finish=FINISH, start_fuel=0, max_stops=2)
    assert ok.status_code == 200 and len(ok.json()["fuel_stops"]) <= 2


def test_stop_penalty_is_a_parameter_and_zero_is_the_pure_optimum(client, make_planner):
    make_planner()
    pure = get(client, start=START, finish=FINISH, start_fuel=0, stop_penalty_usd=0).json()
    practical = get(client, start=START, finish=FINISH, start_fuel=0, stop_penalty_usd=50).json()
    assert len(practical["fuel_stops"]) <= len(pure["fuel_stops"])
    assert Decimal(practical["fuel"]["purchased_cost"]) >= Decimal(pure["fuel"]["purchased_cost"])

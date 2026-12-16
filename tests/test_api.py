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


def falling_price_rows():
    """Prices fall 10c every ~60 mi: the pure optimum tops up at nearly every one."""
    return [
        dict(
            opis_id=200 + i, name=f"FALLING {i}", address="I-99, EXIT 1", city="Town",
            state="IL", country="US", price=4.0 - i * 0.1, price_min=4.0 - i * 0.1,
            price_max=4.0 - i * 0.1, n_quotes=1, lat=LAT0 + i * 0.87, lon=LON + 0.001,
            method="exit", uncertainty_mi=0.5,
        )
        for i in range(12)
    ]  # fmt: skip


@pytest.fixture
def store(tmp_path, request):
    rows = getattr(request, "param", station_rows)()
    path = tmp_path / "stations.csv"
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return StationStore.from_csv(path)


def _hav(p, q):
    from routing.geo.corridor import haversine_mi

    return float(haversine_mi(np.array(p[0]), np.array(p[1]), np.array(q[0]), np.array(q[1])))


class StraightRoad:
    """A straight road along lon -90; stations sit just east of it.

    matrix(): road distance is the straight line, plus an access cost (each way)
    at any station: ACCESS_MI by default, or access[station latitude] to make one
    station's real detour long.
    """

    ACCESS_MI = 0.15

    def __init__(self, fail=None, access=None, matrix_fail=None, ferries=()):
        self.fail = fail
        self.ferries = tuple(ferries)  # vertex ranges of the 200-vertex road
        self.vehicles: list[str] = []
        self.calls = 0
        self.matrix_calls: list[int] = []
        self.access = access or {}
        self.matrix_fail = matrix_fail

    def _access(self, p):
        if abs(p[1] - LON) < 1e-6:  # on the road itself
            return 0.0
        return self.access.get(round(p[0], 3), self.ACCESS_MI)

    def matrix(self, pts, sources, destinations, vehicle="truck"):
        self.matrix_calls.append(len(sources) // 2)
        if self.matrix_fail:
            raise self.matrix_fail
        return [
            [
                _hav(pts[i], pts[j]) + self._access(pts[i]) + self._access(pts[j])
                for j in destinations
            ]
            for i in sources
        ]

    def route(self, pts, avoid_borders=False, avoid_ferries=False, vehicle="truck"):
        self.calls += 1
        self.vehicles.append(vehicle)
        if self.fail:
            raise self.fail
        (a_lat, _a_lon), (b_lat, _b_lon) = pts[0], pts[-1]
        lat = np.linspace(a_lat, b_lat, 200)
        lon = np.full(200, LON)
        dist = abs(b_lat - a_lat) * MI_PER_DEG
        ferry_mi = sum(b - a for a, b in self.ferries) / 199 * dist
        return Route(
            lat, lon, distance_mi=dist, duration_s=36000.0, ferries=self.ferries, ferry_mi=ferry_mi
        )

    def geocode(self, text):
        return None


@pytest.fixture
def make_planner(store, monkeypatch):
    def build(fail=None, **kw):
        ors = StraightRoad(fail, **kw)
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
    meta = body["meta"]
    # One route, one matrix call to measure the chosen stops' detours.
    assert (meta["directions_calls"], meta["matrix_calls"], meta["external_calls"]) == (1, 1, 2)
    assert meta["detour_mode"] == "road"
    assert {s["detour_source"] for s in stops} == {"road"}
    assert set(body["meta"]["timings_ms"]) >= {"route", "match", "optimise", "total"}


def test_route_geometry_comes_in_one_form(client, make_planner):
    make_planner()
    default = get(client, start=START, finish=FINISH).json()["route"]
    assert set(default) == {"polyline"}
    gj = get(client, start=START, finish=FINISH, geometry="geojson").json()["route"]
    assert set(gj) == {"geojson"}
    lat, lon = polyline.decode(default["polyline"])
    coords = gj["geojson"]["coordinates"]
    assert gj["geojson"]["type"] == "LineString" and len(coords) == len(lat)
    assert coords[0] == [pytest.approx(lon[0]), pytest.approx(lat[0])]
    bad = get(client, start=START, finish=FINISH, geometry="kml")
    assert bad.status_code == 400 and "geometry" in bad.json()["error"]["fields"]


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
    assert set(again["meta"]["cache_hits"]) >= {"route", "detours"}
    assert ors.calls == 1 and len(ors.matrix_calls) == 1


@pytest.mark.parametrize(
    "params",
    [
        {"finish": FINISH},
        {"start": START},
        {"start": START, "finish": FINISH, "start_fuel": 1.5},
        {"start": START, "finish": FINISH, "start_fuel": 0.5, "start_fuel_gal": 10},
        {"start": START, "finish": FINISH, "start_fuel_gal": 50.5},  # tank holds 50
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


def test_stay_in_us_says_why_there_is_no_route(client, make_planner):
    make_planner(fail=NoRoute("Route could not be found"))
    r = get(client, start=START, finish=FINISH, stay_in_us="true")
    err = r.json()["error"]
    assert r.status_code == 422 and err["code"] == "no_drivable_route"
    assert err["message"] == "no road between these points stays inside the United States"


def test_stops_carry_their_country(client, make_planner):
    make_planner()
    stops = get(client, start=START, finish=FINISH, start_fuel=0).json()["fuel_stops"]
    assert stops and {s["country"] for s in stops} == {"US"}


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
    assert "detour" in html and "position ±" in html


@pytest.mark.parametrize("store", [falling_price_rows], indirect=True)
def test_html_map_shows_the_fewer_stops_plan_and_warnings(client, make_planner):
    make_planner(matrix_fail=Unavailable("matrix down"))
    html = get(client, start=START, finish=FINISH, start_fuel=0, format="html").content.decode()
    assert "Fewer stops" in html and 'id="toggle-alt"' in html
    assert "road detours unavailable" in html  # warnings are shown, not hidden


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


# -- detour modes -------------------------------------------------------------


def test_estimate_mode_makes_no_matrix_call(client, make_planner):
    ors = make_planner()
    body = get(client, start=START, finish=FINISH, start_fuel=0, detour_mode="estimate").json()
    assert body["meta"]["matrix_calls"] == 0 and ors.matrix_calls == []
    assert body["meta"]["external_calls"] == 1
    for s in body["fuel_stops"]:
        assert s["detour_source"] == "estimate"
        # offroute_mi is rounded to 0.01 in the response; the curve is ~5.6x steep there.
        assert s["detour_mi"] == pytest.approx(
            float(estimate_detour_mi(s["offroute_mi"])), abs=0.04
        )


def test_road_mode_uses_the_measured_detour(client, make_planner):
    make_planner()
    stops = get(client, start=START, finish=FINISH, start_fuel=0).json()["fuel_stops"]
    assert {s["detour_source"] for s in stops} == {"road"}
    for s in stops[1:]:
        # Fake road: straight line plus 0.15 mi access each way, so ~0.3 mi in total
        # (the A->S->B triangle adds a hair for a station 0.05 mi off the road).
        assert s["detour_mi"] == pytest.approx(2 * StraightRoad.ACCESS_MI, abs=0.02)
    # At the very start of the route there is no "before": A is the origin itself,
    # so the detour also includes the station's offset along the road.
    assert stops[0]["mile_marker"] == 0
    assert stops[0]["detour_mi"] == pytest.approx(0.36, abs=0.02)


def test_a_long_real_detour_moves_the_stop(client, make_planner):
    # CHEAP JOE'S looks 0.05 mi off the road, but its only access is 200 mi each way.
    # The estimate picks it; the measured detour must make the plan drop it.
    make_planner()
    est = get(client, start=START, finish=FINISH, start_fuel=0, detour_mode="estimate").json()
    assert "CHEAP JOE'S" in [s["name"] for s in est["fuel_stops"]]
    ors = make_planner(access={36.5: 200.0})
    road = get(client, start=START, finish=FINISH, start_fuel=0).json()
    assert "CHEAP JOE'S" not in [s["name"] for s in road["fuel_stops"]]
    assert {s["detour_source"] for s in road["fuel_stops"]} == {"road"}
    assert road["meta"]["external_calls"] == 1 + len(ors.matrix_calls) <= 3


def test_second_round_measures_replacements_the_first_round_missed(
    client, make_planner, monkeypatch
):
    # Both cheap stations turn out to be 200 mi off-road. With rivals switched off,
    # round 1 measures only the three chosen stops; their replacements (MIDWAY,
    # NORTH STAR) are unmeasured, so round 2 must measure them before answering.
    from routing.services import planner as planner_mod

    monkeypatch.setattr(planner_mod, "RIVAL_PRICE_SLACK", -100.0)
    ors = make_planner(access={36.5: 200.0, 40.5: 200.0})
    body = get(client, start=START, finish=FINISH, start_fuel=0).json()
    names = [s["name"] for s in body["fuel_stops"]]
    assert "CHEAP JOE'S" not in names and "<script>alert(1)</script>" not in names
    assert {s["detour_source"] for s in body["fuel_stops"]} == {"road"}
    assert len(ors.matrix_calls) == 2


def test_a_long_real_detour_can_still_be_worth_it(client, make_planner):
    # 30 mi each way (60 mi, ~6 gal) still pays for itself: ~45 gal at $3.00 instead
    # of $3.80-$4.00 saves ~$36. The optimiser should keep it, with the real detour.
    make_planner(access={36.5: 30.0})
    stops = get(client, start=START, finish=FINISH, start_fuel=0).json()["fuel_stops"]
    joe = next(s for s in stops if s["name"] == "CHEAP JOE'S")
    assert joe["detour_mi"] == pytest.approx(60.0, abs=0.1)


def test_road_mode_falls_back_to_the_estimate_when_the_matrix_is_down(client, make_planner):
    make_planner(matrix_fail=Unavailable("matrix timed out"))
    r = get(client, start=START, finish=FINISH, start_fuel=0)
    assert r.status_code == 200
    body = r.json()
    assert {s["detour_source"] for s in body["fuel_stops"]} == {"estimate"}
    assert any("road detours unavailable" in w for w in body["meta"]["warnings"])


def test_invalid_detour_mode_is_400(client, make_planner):
    make_planner()
    r = get(client, start=START, finish=FINISH, detour_mode="teleport")
    assert r.status_code == 400


def test_tank_size_follows_the_configured_vehicle(client, make_planner, settings):
    make_planner()
    settings.VEHICLE_RANGE_MI, settings.VEHICLE_MPG = 600, 10  # 60 gal tank
    assert get(client, start=START, finish=FINISH, start_fuel_gal=55).status_code == 200


# -- stop weighting and the fewer-stops alternative ------------------------------


@pytest.mark.parametrize("store", [falling_price_rows], indirect=True)
def test_default_is_the_cheapest_plan_and_offers_a_fewer_stops_one(client, make_planner):
    make_planner()
    body = get(client, start=START, finish=FINISH, start_fuel=0).json()
    explicit = get(client, start=START, finish=FINISH, start_fuel=0, stop_penalty_usd=0).json()
    assert body["fuel"]["total_cost"] == explicit["fuel"]["total_cost"]  # default = $0
    alt = body["fewer_stops_alternative"]
    assert alt is not None and alt["stop_penalty_usd"] == 5.0
    assert len(alt["fuel_stops"]) < len(body["fuel_stops"])
    extra = Decimal(alt["extra_cost"])
    assert extra == Decimal(alt["fuel"]["total_cost"]) - Decimal(body["fuel"]["total_cost"])
    assert extra >= 0  # the main plan is the cheapest
    # $5 a stop: each stop dropped must have saved less than $5 of fuel.
    dropped = len(body["fuel_stops"]) - len(alt["fuel_stops"])
    assert extra <= 5 * dropped
    # Accounting holds for the alternative too.
    assert Decimal(alt["fuel"]["purchased_cost"]) == sum(
        Decimal(s["cost"]) for s in alt["fuel_stops"]
    )


@pytest.mark.parametrize("store", [falling_price_rows], indirect=True)
def test_no_alternative_when_already_weighing_stops(client, make_planner):
    make_planner()
    body = get(client, start=START, finish=FINISH, start_fuel=0, stop_penalty_usd=5).json()
    assert body["fewer_stops_alternative"] is None


def test_no_alternative_when_it_would_not_save_a_stop(client, make_planner):
    make_planner()
    # 207 mi on a full tank: no stop to drop.
    body = get(client, start=START, finish=f"38.0,{LON}").json()
    assert body["fuel_stops"] == [] and body["fewer_stops_alternative"] is None


def test_free_text_endpoints_leave_no_call_for_measuring_detours(client, make_planner, monkeypatch):
    # Free-text start and finish (2 geocodes) + the route = 3: no call left for
    # measuring detours, so the estimate is used and the response says so.
    # (Detour measuring never pushes a request past 3. The route itself can: a trip
    # over the provider's 6,000 km straight-line cap, which only Alaska trips reach,
    # or an endpoint more than 350 m from any road. Those cases are tested in
    # test_route_service.py.)
    from routing.upstream.ors import GeocodeHit

    ors = make_planner()
    hits = {
        "somewhere south": GeocodeHit(LAT0, LON, "S", "USA"),
        "somewhere north": GeocodeHit(LAT1, LON, "N", "USA"),
    }
    monkeypatch.setattr(ors, "geocode", lambda text: hits.get(text), raising=False)
    body = get(client, start="somewhere south", finish="somewhere north", start_fuel=0).json()
    meta = body["meta"]
    assert meta["external_calls"] == 3 and meta["matrix_calls"] == 0
    assert {s["detour_source"] for s in body["fuel_stops"]} == {"estimate"}
    n = len(body["fuel_stops"])
    assert (
        f"{n} of {n} stop detours estimated, not measured: the request had used its 3 "
        "provider calls" in meta["warnings"]
    )


@pytest.mark.parametrize("store", [falling_price_rows], indirect=True)
def test_second_matrix_round_only_if_it_fits_in_three_calls(client, make_planner, monkeypatch):
    from routing.services import planner as planner_mod

    monkeypatch.setattr(planner_mod, "RIVAL_PRICE_SLACK", -100.0)  # force a second round
    ors = make_planner(access={round(LAT0 + 3 * 0.87, 3): 200.0, round(LAT0 + 7 * 0.87, 3): 200.0})
    body = get(client, start=START, finish=FINISH, start_fuel=0).json()
    assert body["meta"]["external_calls"] <= 3
    assert len(ors.matrix_calls) <= 2


def test_ferry_miles_burn_no_fuel_and_stations_beside_the_ferry_are_skipped(client, make_planner):
    # Vertices 20-60 of 199 are a ferry: route miles ~69-278 of 691. CHEAP JOE'S
    # (mile ~104) and MIDWAY (mile ~207) are beside the water, not on the road.
    make_planner(ferries=[(20, 60)])
    body = get(client, start=START, finish=FINISH, start_fuel=0).json()
    names = [s["name"] for s in body["fuel_stops"]]
    assert "CHEAP JOE'S" not in names and "MIDWAY" not in names
    ferry = body["distance_mi"] * 40 / 199
    assert body["ferry_mi"] == pytest.approx(ferry, abs=0.1)
    assert body["ferries"] == [
        [pytest.approx(ferry / 40 * 20, abs=0.1), pytest.approx(ferry / 40 * 60, abs=0.1)]
    ]
    burned = float(body["fuel"]["total_gallons"]) * 10
    detours = sum(s["detour_mi"] for s in body["fuel_stops"])
    assert burned == pytest.approx(body["distance_mi"] - body["ferry_mi"] + detours, abs=0.05)
    assert any("by ferry" in w and "avoid_ferries=true" in w for w in body["meta"]["warnings"])


def test_without_a_ferry_the_ferry_fields_are_empty(client, make_planner):
    make_planner()
    body = get(client, start=START, finish=FINISH).json()
    assert (body["ferry_mi"], body["ferries"]) == (0.0, [])


def test_vehicle_defaults_to_truck_and_reaches_the_router(client, make_planner):
    ors = make_planner()
    assert get(client, start=START, finish=FINISH).json()["meta"]["vehicle"] == "truck"
    assert get(client, start=START, finish=FINISH, vehicle="car").json()["meta"]["vehicle"] == "car"
    assert ors.vehicles == ["truck", "car"]
    assert get(client, start=START, finish=FINISH, vehicle="bus").status_code == 400


def test_a_truck_plan_says_stops_are_not_checked_for_truck_access(client, make_planner):
    from routing.services.planner import TRUCK_ACCESS_NOTE

    make_planner()
    truck = get(client, start=START, finish=FINISH, start_fuel=0).json()
    car = get(client, start=START, finish=FINISH, start_fuel=0, vehicle="car").json()
    assert truck["fuel_stops"] and TRUCK_ACCESS_NOTE in truck["meta"]["warnings"]
    assert TRUCK_ACCESS_NOTE not in car["meta"]["warnings"]
    page = client.get(
        "/api/v1/route", {"start": START, "finish": FINISH, "start_fuel": 0, "format": "html"}
    )
    assert "not checked for truck access" in page.content.decode()


def test_the_documented_response_is_the_real_response(client, make_planner):
    # The OpenAPI response shape (routing/serializers.py, *Out) is written by hand;
    # this fails if it drifts from what routing/presenters.py actually returns.
    from routing.serializers import AlternativeOut, MetaOut, StopOut, TripOut

    make_planner()
    body = client.get("/api/v1/route", {"start": START, "finish": FINISH}).json()
    assert set(body) == set(TripOut().fields)
    assert set(body["meta"]) == set(MetaOut().fields)
    assert body["fuel_stops"] and set(body["fuel_stops"][0]) == set(StopOut().fields)
    assert set(body["fuel"]) == set(TripOut().fields["fuel"].fields)
    alt = body["fewer_stops_alternative"]
    assert alt is None or set(alt) == set(AlternativeOut().fields)

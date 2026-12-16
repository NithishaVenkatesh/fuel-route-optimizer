"""Live trips against the real routing provider.

Not part of the default run (pyproject: -m 'not live'). Run with

    ORS_API_KEY=... uv run pytest -m live

About 20 provider calls in all. The assertions are invariants rather than exact
dollar figures, which move as routes and the OSM-derived data change: call counts,
error codes, and an independent replay of every plan through a simulated tank.
"""

from __future__ import annotations

import os
from decimal import Decimal
from typing import Any

import pytest
from django.conf import settings
from django.test import Client

from routing import wiring
from routing.upstream import polyline

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not os.environ.get("ORS_API_KEY"), reason="ORS_API_KEY is not set"),
]

# The response rounds stop positions to 0.1 mi, so the gap between two stops can be
# off by 0.1 mi; detours (0.01 mi) and gallons (0.001) add a little more. Plans that
# arrive exactly empty, as the optimiser's often do, need this much slack.
EPS_MI = 0.12


@pytest.fixture(autouse=True)
def _real_provider(settings):
    settings.ORS_API_KEY = os.environ["ORS_API_KEY"]
    settings.ALLOWED_HOSTS = ["testserver"]
    wiring.planner.cache_clear()
    yield
    wiring.planner.cache_clear()


def route(**params: str) -> tuple[int, dict[str, Any]]:
    r = Client().get("/api/v1/route", params)
    return r.status_code, r.json() if r["Content-Type"].startswith("application/json") else {}


def replay(body: dict[str, Any], start_fuel_mi: float) -> None:
    """Drive the returned plan through a tank and check it never runs dry or overflows.

    Independent of the optimiser: it uses only what the response says (stop miles,
    detours, gallons). A detour is driven out before buying and back after.
    """
    mpg, tank = settings.VEHICLE_MPG, settings.VEHICLE_RANGE_MI
    fuel, at = start_fuel_mi, 0.0
    for s in sorted(body["fuel_stops"], key=lambda s: s["mile_marker"]):
        leg = s["detour_mi"] / 2
        fuel -= s["mile_marker"] - at + leg
        assert fuel >= -EPS_MI, f"runs dry before {s['name']} at mile {s['mile_marker']}"
        fuel += float(s["gallons"]) * mpg
        assert fuel <= tank + EPS_MI, f"overfills the tank at {s['name']}"
        fuel -= leg
        at = s["mile_marker"]
    fuel -= body["distance_mi"] - at
    assert fuel >= -EPS_MI, "runs dry before the finish"

    stops, f = body["fuel_stops"], body["fuel"]
    assert Decimal(f["purchased_cost"]) == sum(Decimal(s["cost"]) for s in stops)
    for s in stops:
        # The cost uses the exact price; the response rounds it to 3 decimals.
        gallons = Decimal(s["gallons"])
        slack = gallons * Decimal("0.0005") + Decimal("0.0051")
        assert abs(Decimal(s["cost"]) - gallons * Decimal(str(s["price_per_gallon"]))) <= slack
    assert Decimal(f["total_cost"]) == Decimal(f["purchased_cost"]) + Decimal(
        f["starting_fuel_value"]
    )


def test_coast_to_coast_one_route_call_detours_measured_then_cached():
    status, b = route(start="Los Angeles, CA", finish="New York, NY")
    assert status == 200
    m = b["meta"]
    assert 2700 < b["distance_mi"] < 2900
    assert (m["geocode_calls"], m["directions_calls"]) == (0, 1)
    assert m["external_calls"] <= 3 and m["matrix_calls"] >= 1
    assert all(s["detour_source"] == "road" for s in b["fuel_stops"]) or m["warnings"]
    replay(b, settings.VEHICLE_RANGE_MI)
    alt = b["fewer_stops_alternative"]
    if alt:
        assert len(alt["fuel_stops"]) < len(b["fuel_stops"]) and Decimal(alt["extra_cost"]) >= 0

    status, again = route(start="Los Angeles, CA", finish="New York, NY")
    assert status == 200 and again["meta"]["external_calls"] == 0
    assert again["fuel"] == b["fuel"]


def test_longest_lower_48_trips_are_one_route_call_in_any_city_form():
    status, b = route(start="Seattle WA", finish="Miami, Florida 33101")
    assert status == 200
    assert (b["meta"]["geocode_calls"], b["meta"]["directions_calls"]) == (0, 1)
    replay(b, settings.VEHICLE_RANGE_MI)


def test_short_trip_on_a_full_tank_needs_no_stop():
    status, b = route(start="Chicago, IL", finish="Indianapolis, IN")
    assert status == 200 and b["fuel_stops"] == []
    assert b["meta"]["external_calls"] == 1
    replay(b, settings.VEHICLE_RANGE_MI)


def test_starting_empty_and_a_stop_cap_that_is_too_low():
    status, b = route(start="Dallas, TX", finish="Denver, CO", start_fuel="0")
    assert status == 200 and len(b["fuel_stops"]) >= 2
    replay(b, float(b["fuel"]["starting_fuel_used_gallons"]) * settings.VEHICLE_MPG)

    status, e = route(start="Dallas, TX", finish="Denver, CO", start_fuel="0", max_stops="1")
    assert status == 422 and e["error"]["code"] == "max_stops_too_low"
    assert e["error"]["min_stops_needed"] >= 2


def test_endpoint_off_the_road_is_snapped_once_and_said_so():
    status, b = route(start="Cheyenne, WY", finish="Casper, WY")
    assert status == 200 and b["meta"]["directions_calls"] == 2
    assert any("no road within 350 m" in w for w in b["meta"]["warnings"])


def test_alaska_trip_is_split_and_the_fuel_gap_is_located():
    status, e = route(start="Key West, FL", finish="Anchorage, AK")
    assert status == 422 and e["error"]["code"] == "no_fuel_in_range"
    assert 0 < e["error"]["gap_start_mi"] < e["error"]["gap_end_mi"]


def test_no_road_to_hawaii_and_canada_is_refused_offline():
    status, e = route(start="Honolulu, HI", finish="Seattle, WA")
    assert status == 422 and e["error"]["code"] == "no_drivable_route"
    status, e = route(start="Toronto, ON", finish="Chicago, IL")
    assert status == 422 and e["error"]["code"] == "outside_usa"


def test_free_text_addresses_are_geocoded():
    status, b = route(
        start="1600 Pennsylvania Ave NW, Washington, DC", finish="Empire State Building, New York"
    )
    assert status == 200 and b["meta"]["geocode_calls"] == 2
    assert 200 < b["distance_mi"] < 260
    assert b["meta"]["external_calls"] <= 3


def test_estimate_mode_is_one_call_and_says_so():
    status, b = route(start="Los Angeles, CA", finish="Boston, MA", detour_mode="estimate")
    assert status == 200 and b["meta"]["external_calls"] == 1
    assert {s["detour_source"] for s in b["fuel_stops"]} == {"estimate"}
    replay(b, settings.VEHICLE_RANGE_MI)


def test_both_geometries_describe_the_same_route_and_the_map_renders():
    _, p = route(start="Chicago, IL", finish="Indianapolis, IN")
    _, g = route(start="Chicago, IL", finish="Indianapolis, IN", geometry="geojson")
    lat, lon = polyline.decode(p["route"]["polyline"])
    coords = g["route"]["geojson"]["coordinates"]
    assert len(coords) == len(lat)
    assert coords[0] == [pytest.approx(lon[0]), pytest.approx(lat[0])]
    html = Client().get(
        "/api/v1/route", {"start": "Chicago, IL", "finish": "Indianapolis, IN", "format": "html"}
    )
    assert html.status_code == 200 and b"decodePolyline" in html.content

import json
import logging
from pathlib import Path

import httpx
import pytest
import respx

from routing.upstream import polyline
from routing.upstream.ors import (
    NoRoute,
    OrsClient,
    PointNotRoutable,
    RouteTooLong,
    Unavailable,
)

FIX = Path(__file__).parent / "fixtures"
DIRECTIONS = "https://ors.test/v2/directions/driving-hgv/json"
GEOCODE = "https://ors.test/pelias/v1/search"
KEY = "test-key-123"


@pytest.fixture
def client():
    c = OrsClient(KEY, DIRECTIONS, GEOCODE, timeout_s=1.0, retry_base_s=0.0)
    yield c
    c.close()


def ors_error(code, message, status=404):
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def test_polyline_reference_example():
    lat, lon = polyline.decode("_p~iF~ps|U_ulLnnqC_mqNvxq`@")
    assert lat.tolist() == pytest.approx([38.5, 40.7, 43.252])
    assert lon.tolist() == pytest.approx([-120.2, -120.95, -126.453])


@pytest.mark.parametrize("bad", ["_p~iF~ps|U_ulL", "_p~iF", "\x01\x02"])
def test_polyline_rejects_garbage(bad):
    with pytest.raises(ValueError):
        polyline.decode(bad)


@respx.mock
def test_route_decodes_real_response(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    call = respx.post(DIRECTIONS).mock(return_value=httpx.Response(200, json=body))
    r = client.route([(41.8781, -87.6298), (39.7684, -86.1581)])
    assert r.distance_mi == pytest.approx(185.3, abs=0.2)
    assert r.lat[0] == pytest.approx(41.878, abs=0.01)
    assert r.lat[-1] == pytest.approx(39.768, abs=0.01)
    req = call.calls.last.request
    assert req.headers["Authorization"] == KEY
    sent = json.loads(req.content)
    assert sent["coordinates"][0] == [-87.6298, 41.8781]  # lon,lat order on the wire
    assert sent["instructions"] is False


@respx.mock
def test_unroutable_point_names_the_coordinate(client):
    respx.post(DIRECTIONS).mock(
        return_value=ors_error(
            2010,
            "Could not find routable point within a radius of 350.0 meters "
            "of specified coordinate 1: -87.0 43.5.",
        )
    )
    with pytest.raises(PointNotRoutable) as err:
        client.route([(41.0, -87.0), (43.5, -87.0)])
    assert err.value.index == 1


@respx.mock
def test_no_route_and_too_long(client):
    respx.post(DIRECTIONS).mock(
        side_effect=[ors_error(2009, "Route could not be found"), ors_error(2004, "too far", 400)]
    )
    with pytest.raises(NoRoute):
        client.route([(21.3, -157.8), (47.6, -122.3)])
    with pytest.raises(RouteTooLong):
        client.route([(24.5, -81.8), (61.2, -149.9)])


@respx.mock
def test_429_is_retried_once_then_succeeds(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    route = respx.post(DIRECTIONS).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "0"}),
            httpx.Response(200, json=body),
        ]
    )
    client.route([(41.8, -87.6), (39.7, -86.1)])
    assert route.call_count == 2


@respx.mock
def test_persistent_5xx_becomes_unavailable_after_one_retry(client):
    route = respx.post(DIRECTIONS).mock(return_value=httpx.Response(502))
    with pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])
    assert route.call_count == 2


@respx.mock
def test_timeout_becomes_unavailable(client):
    respx.post(DIRECTIONS).mock(side_effect=httpx.ReadTimeout("slow"))
    with pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])


@respx.mock
def test_bad_key_is_unavailable_and_not_retried(client):
    route = respx.post(DIRECTIONS).mock(
        return_value=httpx.Response(403, json={"error": "Access denied"})
    )
    with pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])
    assert route.call_count == 1


@respx.mock
def test_html_error_page_is_handled(client):
    # The retired api.openrouteservice.org host answers 410 with an HTML page.
    respx.post(DIRECTIONS).mock(return_value=httpx.Response(410, text="<html>Deprecated</html>"))
    with pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])


@respx.mock
def test_rate_limit_header_is_recorded(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    respx.post(DIRECTIONS).mock(
        return_value=httpx.Response(200, json=body, headers={"x-ratelimit-remaining": "1234"})
    )
    client.route([(41.8, -87.6), (39.7, -86.1)])
    assert client.rate_remaining["directions"] == 1234


@respx.mock
def test_geocode(client):
    body = json.loads((FIX / "pelias_white_house.json").read_text())
    call = respx.get(GEOCODE).mock(return_value=httpx.Response(200, json=body))
    hit = client.geocode("1600 Pennsylvania Ave NW, Washington, DC")
    assert hit and hit.lat == pytest.approx(38.8975, abs=0.001)
    assert hit.country == "USA"
    # Not restricted to the US: a foreign hit must be visible so it can be rejected.
    assert "boundary.country" not in call.calls.last.request.url.params


@respx.mock
def test_geocode_no_result(client):
    respx.get(GEOCODE).mock(return_value=httpx.Response(200, json={"features": []}))
    assert client.geocode("zzzz qqqq") is None


@respx.mock
def test_key_never_logged(client, caplog):
    respx.post(DIRECTIONS).mock(return_value=httpx.Response(500))
    with caplog.at_level(logging.DEBUG), pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])
    assert KEY not in caplog.text


def test_configured_endpoint_matches_the_response_format_we_parse(settings):
    # The client decodes an encoded polyline from the /json endpoint; /geojson returns
    # a FeatureCollection with no "routes" key and every request would fail.
    assert settings.ORS_DIRECTIONS_URL.rstrip("/").endswith("/driving-hgv/json")
    assert settings.ORS_GEOCODE_URL.rstrip("/").endswith("/pelias/v1/search")


@respx.mock
def test_geojson_shaped_response_is_reported_not_crashing(client):
    respx.post(DIRECTIONS).mock(
        return_value=httpx.Response(200, json={"type": "FeatureCollection", "features": []})
    )
    with pytest.raises(Unavailable):
        client.route([(41.8, -87.6), (39.7, -86.1)])


MATRIX = "https://ors.test/v2/matrix/driving-hgv"


@pytest.fixture
def mclient():
    c = OrsClient(KEY, DIRECTIONS, GEOCODE, timeout_s=1.0, retry_base_s=0.0, matrix_url=MATRIX)
    yield c
    c.close()


@respx.mock
def test_matrix_sends_lon_lat_and_miles_and_keeps_unroutable_cells(mclient):
    call = respx.post(MATRIX).mock(
        return_value=httpx.Response(200, json={"distances": [[1.5, None], [2.0, 3.25]]})
    )
    out = mclient.matrix([(41.0, -87.0), (40.0, -86.0), (39.0, -85.0)], [0, 1], [1, 2])
    assert out == [[1.5, None], [2.0, 3.25]]
    body = json.loads(call.calls.last.request.content)
    assert body["locations"][0] == [-87.0, 41.0]
    assert (body["sources"], body["destinations"], body["units"]) == ([0, 1], [1, 2], "mi")
    assert call.calls.last.request.headers["Authorization"] == KEY


@respx.mock
@pytest.mark.parametrize(
    "payload", [{}, {"distances": [[1.0]]}, {"distances": [[1.0, 2.0], [3.0]]}, {"distances": "x"}]
)
def test_malformed_matrix_is_unavailable_not_a_crash(mclient, payload):
    respx.post(MATRIX).mock(return_value=httpx.Response(200, json=payload))
    with pytest.raises(Unavailable):
        mclient.matrix([(41.0, -87.0), (40.0, -86.0), (39.0, -85.0)], [0, 1], [1, 2])


def test_matrix_without_a_url_is_unavailable(client):
    with pytest.raises(Unavailable):
        client.matrix([(41.0, -87.0)], [0], [0])


@respx.mock
def test_a_retried_call_is_charged_to_the_daily_budget_twice():
    import time as _time

    import numpy as np
    from django.core.cache.backends.locmem import LocMemCache

    from routing.services.routes import BudgetExhausted, CallLog, RouteService
    from routing.services.snap import SnapIndex

    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    respx.post(DIRECTIONS).mock(
        side_effect=[httpx.Response(503), httpx.Response(200, json=body)] * 2
    )
    c = OrsClient(KEY, DIRECTIONS, GEOCODE, timeout_s=1.0, retry_base_s=0.0)
    cache = LocMemCache(f"b{_time.monotonic_ns()}", {})
    svc = RouteService(
        client=c, cache=cache, snap=SnapIndex(np.empty(0), np.empty(0)), daily_directions_budget=3
    )
    svc._call_directions([(41.8781, -87.6298), (39.7684, -86.1581)], CallLog())
    from datetime import UTC, datetime

    day = datetime.now(UTC).strftime("%Y%m%d")
    assert cache.get(f"fro:budget:directions:{day}") == 2  # first try + retry
    # The third provider request fits the budget of 3; its retry would be the fourth.
    with pytest.raises(BudgetExhausted):
        svc._call_directions([(41.8781, -87.6298), (39.7684, -86.1581)], CallLog())
    c.close()


@respx.mock
def test_route_reads_ferries_and_countries_and_sends_the_options(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    body["routes"][0]["extras"] = {
        "waytype": {
            "values": [[0, 5, 1], [5, 9, 9], [9, 20, 2]],
            "summary": [{"value": 9.0, "distance": 16093.44}, {"value": 1.0, "distance": 1.0}],
        },
        "countryinfo": {"values": [[0, 3, 214], [3, 7, 35], [7, 9, 128], [9, 20, 214]]},
    }
    call = respx.post(DIRECTIONS.replace("driving-hgv", "driving-car")).mock(
        return_value=httpx.Response(200, json=body)
    )
    r = client.route([(41.8781, -87.6298), (39.7684, -86.1581)], vehicle="car")
    assert r.ferries == ((5, 9),) and r.ferry_mi == pytest.approx(10.0)
    assert r.abroad == ((3, 7, "Canada"), (7, 9, "Mexico"))
    assert r.driving_mi == pytest.approx(r.distance_mi - 10.0)
    sent = json.loads(call.calls[0].request.content)
    assert sent["extra_info"] == ["waytype", "countryinfo"] and "options" not in sent

    client.route(
        [(41.8781, -87.6298), (39.7684, -86.1581)],
        avoid_borders=True,
        avoid_ferries=True,
        vehicle="car",
    )
    sent = json.loads(call.calls[1].request.content)
    assert sent["options"] == {"avoid_borders": "all", "avoid_features": ["ferries"]}


@respx.mock
def test_route_without_extras_has_no_ferries_or_borders(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    body["routes"][0].pop("extras", None)
    respx.post(DIRECTIONS).mock(return_value=httpx.Response(200, json=body))
    r = client.route([(41.8781, -87.6298), (39.7684, -86.1581)])
    assert (r.ferries, r.abroad, r.ferry_mi) == ((), (), 0.0)


def test_for_vehicle_sets_the_profile_segment():
    from routing.upstream.ors import for_vehicle

    assert for_vehicle(DIRECTIONS, "car") == "https://ors.test/v2/directions/driving-car/json"
    assert for_vehicle(MATRIX, "car") == "https://ors.test/v2/matrix/driving-car"
    assert (
        for_vehicle("https://x/v2/matrix/driving-car", "truck") == "https://x/v2/matrix/driving-hgv"
    )
    with pytest.raises(ValueError):
        for_vehicle("https://x/v2/directions/json", "truck")


@respx.mock
def test_a_truck_is_routed_with_its_dimensions_and_a_car_without(client):
    body = json.loads((FIX / "ors_chicago_indianapolis.json").read_text())
    truck = respx.post(DIRECTIONS).mock(return_value=httpx.Response(200, json=body))
    car = respx.post(DIRECTIONS.replace("driving-hgv", "driving-car")).mock(
        return_value=httpx.Response(200, json=body)
    )
    pts = [(41.8781, -87.6298), (39.7684, -86.1581)]
    client.route(pts)
    opts = json.loads(truck.calls[0].request.content)["options"]
    assert opts["vehicle_type"] == "hgv"
    assert opts["profile_params"]["restrictions"] == {
        "height": 4.11, "width": 2.59, "length": 21.95, "weight": 36.29, "axleload": 9.07,
    }  # fmt: skip
    client.route(pts, vehicle="car")
    assert "options" not in json.loads(car.calls[0].request.content)


@respx.mock
def test_the_matrix_uses_the_vehicle_profile():
    c = OrsClient(KEY, DIRECTIONS, GEOCODE, timeout_s=1.0, retry_base_s=0.0, matrix_url=MATRIX)
    ok = httpx.Response(200, json={"distances": [[1.0]]})
    truck = respx.post(MATRIX).mock(return_value=ok)
    car = respx.post(MATRIX.replace("driving-hgv", "driving-car")).mock(return_value=ok)
    c.matrix([(1.0, 1.0), (2.0, 2.0)], [0], [1])
    c.matrix([(1.0, 1.0), (2.0, 2.0)], [0], [1], vehicle="car")
    assert truck.call_count == 1 and car.call_count == 1


@respx.mock
def test_connection_failure_is_unavailable(client):
    respx.post(DIRECTIONS).mock(side_effect=httpx.ConnectError("refused"))
    with pytest.raises(Unavailable, match="ConnectError"):
        client.route([(40.0, -90.0), (41.0, -90.0)])


@respx.mock
def test_a_200_that_is_not_json_is_unavailable(client):
    respx.post(DIRECTIONS).mock(return_value=httpx.Response(200, text="<html>maintenance</html>"))
    with pytest.raises(Unavailable, match="invalid JSON"):
        client.route([(40.0, -90.0), (41.0, -90.0)])

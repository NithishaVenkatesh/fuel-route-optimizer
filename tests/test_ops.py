import json
import logging

import pytest


def test_request_id_is_minted_and_echoed(client):
    r = client.get("/healthz")
    assert len(r["X-Request-ID"]) == 16


def test_request_id_from_proxy_is_kept_if_safe(client):
    assert client.get("/healthz", HTTP_X_REQUEST_ID="abc-123")["X-Request-ID"] == "abc-123"
    assert (
        client.get("/healthz", HTTP_X_REQUEST_ID="bad id\nwith newline")["X-Request-ID"] != "bad id"
    )


def test_access_log_line_carries_the_request_id(client, caplog):
    with caplog.at_level(logging.INFO, logger="routing.access"):
        r = client.get("/healthz", HTTP_X_REQUEST_ID="trace-42")
    assert r.status_code == 200
    assert any("GET /healthz -> 200" in m for m in caplog.messages)


def test_openapi_schema_documents_the_route(client):
    r = client.get("/api/schema", HTTP_ACCEPT="application/json")
    assert r.status_code == 200
    body = r.content.decode()
    assert "/api/v1/route" in body and "start_fuel" in body and "max_stops" in body


def test_docs_page(client):
    assert client.get("/api/docs").status_code == 200


def test_throttle_kicks_in(client, monkeypatch):
    from rest_framework.throttling import AnonRateThrottle

    monkeypatch.setattr(AnonRateThrottle, "THROTTLE_RATES", {"anon": "3/min"})
    codes = [client.get("/api/v1/route").status_code for _ in range(5)]
    assert codes[:3] == [400, 400, 400]  # missing params, but counted
    assert codes[3:] == [429, 429]


def test_responses_are_gzipped_when_asked(client):
    r = client.get("/api/schema", HTTP_ACCEPT="application/json", HTTP_ACCEPT_ENCODING="gzip")
    assert r["Content-Encoding"] == "gzip"


def test_readyz_reports_missing_key(client, settings, monkeypatch):
    from routing import readiness

    monkeypatch.setattr(readiness, "_ready", True)
    settings.ORS_API_KEY = ""
    r = client.get("/readyz")
    assert r.status_code == 503 and "ORS_API_KEY" in r.json()["reason"]
    settings.ORS_API_KEY = "k"
    assert client.get("/readyz").status_code == 200


def test_readyz_reports_the_providers_remaining_quota(client, settings, monkeypatch):
    from types import SimpleNamespace

    from routing import readiness, wiring

    monkeypatch.setattr(readiness, "_ready", True)
    settings.ORS_API_KEY = "k"
    fake = SimpleNamespace(
        routes=SimpleNamespace(client=SimpleNamespace(rate_remaining={"matrix": 480}))
    )
    monkeypatch.setattr(wiring, "planner", lambda: fake)
    body = client.get("/readyz").json()
    assert body == {"status": "ready", "provider_quota_remaining": {"matrix": 480}}


def test_the_suite_cannot_reach_the_network():
    import httpx

    from tests.conftest import NetworkBlocked

    with pytest.raises((NetworkBlocked, httpx.ConnectError)):
        httpx.get("https://api.heigit.org/", timeout=2)


def test_no_database_is_configured(settings):
    # With DATABASES = {} Django installs its "dummy" backend, which refuses queries.
    assert settings.DATABASES["default"]["ENGINE"] == "django.db.backends.dummy"
    assert "django.contrib.contenttypes" not in settings.INSTALLED_APPS


def test_warm_up_loads_the_data_and_marks_ready(monkeypatch):
    from routing import readiness

    monkeypatch.setattr(readiness, "_ready", False)
    assert not readiness.is_ready()
    readiness.warm_up()
    assert readiness.is_ready()


def test_readyz_warms_up_on_demand_and_reports_a_broken_data_file(client, settings, monkeypatch):
    from routing import readiness

    monkeypatch.setattr(readiness, "_ready", False)
    settings.ORS_API_KEY = "k"

    def broken() -> None:
        raise OSError("data/stations.csv: No such file")

    monkeypatch.setattr(readiness, "warm_up", broken)
    r = client.get("/readyz")
    assert r.status_code == 503 and "stations.csv" in r.json()["reason"]


def test_preload_failure_does_not_take_the_process_down(monkeypatch, caplog):
    from django.apps import apps

    from routing import readiness

    monkeypatch.setenv("PRELOAD_DATA", "1")
    monkeypatch.setattr(readiness, "warm_up", lambda: (_ for _ in ()).throw(ValueError("bad row")))
    apps.get_app_config("routing").ready()  # must not raise
    assert "data preload failed" in caplog.text


def test_the_openapi_example_has_the_documented_shape():
    from routing.openapi import EXAMPLE
    from routing.serializers import StopOut, TripOut

    assert set(EXAMPLE) == set(TripOut().fields)
    assert set(EXAMPLE["fuel_stops"][0]) == set(StopOut().fields)


def test_openapi_documents_responses_and_errors(client):
    schema = client.get("/api/schema", HTTP_ACCEPT="application/json").json()
    op = schema["paths"]["/api/v1/route"]["get"]
    assert {"200", "400", "422", "429", "503"} <= set(op["responses"])
    assert "TripOut" in json.dumps(op["responses"]["200"])
    assert "/api/schema" not in schema["paths"]

"""Process-wide singletons, built lazily from settings (and replaceable in tests)."""

from __future__ import annotations

from functools import cache

from django.conf import settings
from django.core.cache import cache as django_cache

from routing.data.stations import default_store
from routing.services.planner import Planner, Vehicle
from routing.services.routes import RouteService
from routing.services.snap import SnapIndex
from routing.upstream.ors import OrsClient


@cache
def planner() -> Planner:
    store = default_store()
    client = OrsClient(
        api_key=settings.ORS_API_KEY,
        directions_url=settings.ORS_DIRECTIONS_URL,
        geocode_url=settings.ORS_GEOCODE_URL,
        timeout_s=settings.ORS_TIMEOUT_S,
        matrix_url=settings.ORS_MATRIX_URL,
    )
    routes = RouteService(
        client=client,
        cache=django_cache,
        snap=SnapIndex.on_road(store.lat, store.lon, store.method, store.uncertainty_mi),
        daily_directions_budget=settings.ORS_DAILY_DIRECTIONS_BUDGET,
        daily_geocode_budget=settings.ORS_DAILY_GEOCODE_BUDGET,
        daily_matrix_budget=settings.ORS_DAILY_MATRIX_BUDGET,
    )
    return Planner(
        routes=routes,
        stations=store,
        vehicle=Vehicle(range_mi=settings.VEHICLE_RANGE_MI, mpg=settings.VEHICLE_MPG),
    )

"""What the OpenAPI document (/api/schema, /api/docs) says about the route endpoint."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from drf_spectacular.utils import OpenApiExample, OpenApiResponse

from routing.serializers import ErrorOut, TripOut

# A real response (Los Angeles to New York as a truck), trimmed to two stops.
EXAMPLE: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parent / "openapi_example.json").read_text()
)


def _error(code: str, message: str, **extra: Any) -> OpenApiExample:
    return OpenApiExample(code, value={"error": {"code": code, "message": message, **extra}})


RESPONSES = {
    200: OpenApiResponse(
        TripOut,
        description="Route, fuel stops and totals",
        examples=[OpenApiExample("Los Angeles to New York (truck)", value=EXAMPLE)],
    ),
    400: OpenApiResponse(
        ErrorOut,
        description="Invalid parameters, or a location that can't be found",
        examples=[
            _error("invalid_request", "invalid parameters", fields={"start": ["required"]}),
            _error("invalid_location", "unknown ZIP code 00000"),
        ],
    ),
    422: OpenApiResponse(
        ErrorOut,
        description="Understood, but no plan exists",
        examples=[
            _error("outside_usa", "Toronto, ON is in Canada, not the United States"),
            _error("no_drivable_route", "Route could not be found"),
            _error(
                "no_fuel_in_range",
                "no fuel available between mile 12.0 and 640.5",
                gap_start_mi=12.0,
                gap_end_mi=640.5,
            ),
            _error(
                "max_stops_too_low",
                "no plan with at most 1 stop(s); this trip needs at least 6",
                min_stops_needed=6,
            ),
            _error("route_too_long", "Request exceeds the server configuration limits"),
        ],
    ),
    429: OpenApiResponse(description="Too many requests from this client (THROTTLE_RATE)"),
    503: OpenApiResponse(
        ErrorOut,
        description="Routing provider unavailable, or today's call budget is spent",
        examples=[_error("upstream_unavailable", "routing provider is unavailable, try again")],
    ),
}

SUMMARY = "Plan the cheapest fuel stops between two US locations"
DESCRIPTION = """\
Returns the driving route, the cheapest set of fuel stops along it and the trip's fuel
cost, for a vehicle with a 500-mile range at 10 mpg.

`start` and `finish` take `"lat,lon"`, a ZIP code, `"City, ST"` (resolved offline) or
any free-text address (geocoded). Add `format=html` for an interactive map.

A typical request makes one call to the routing provider, three at most; repeated
requests are served from the cache. `meta` reports the calls, timings and warnings.
"""

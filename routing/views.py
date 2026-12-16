from __future__ import annotations

import logging
from typing import Any

from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import render
from drf_spectacular.utils import OpenApiResponse, extend_schema
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from routing import wiring
from routing.geo.endpoints import LocationError, OutsideUSA
from routing.optimizer.types import Infeasible, TooFewStops
from routing.presenters import trip_to_json
from routing.serializers import RouteQuery
from routing.services.planner import TripRequest
from routing.upstream.ors import NoRoute, PointNotRoutable, RouteTooLong, Unavailable

log = logging.getLogger(__name__)


def healthz(request: HttpRequest) -> JsonResponse:
    """Liveness probe: the process is up and serving."""
    return JsonResponse({"status": "ok"})


def readyz(request: HttpRequest) -> JsonResponse:
    """Readiness probe: data loaded and the provider key configured."""
    from django.conf import settings

    from routing.readiness import is_ready, warm_up

    if not is_ready():
        try:
            warm_up()
        except (OSError, ValueError) as exc:
            return JsonResponse({"status": "not ready", "reason": str(exc)}, status=503)
    if not settings.ORS_API_KEY:
        return JsonResponse({"status": "not ready", "reason": "ORS_API_KEY is not set"}, status=503)
    from routing.wiring import planner

    # What the provider said was left of today's quota on its last response, per
    # service. Empty until the first call after a restart.
    quota = dict(planner().routes.client.rate_remaining)
    return JsonResponse({"status": "ready", "provider_quota_remaining": quota})


def _error(status: int, code: str, message: str, **extra: Any) -> Response:
    return Response({"error": {"code": code, "message": message, **extra}}, status=status)


_RESPONSES = {
    200: OpenApiResponse(description="Route, fuel stops and totals"),
    400: OpenApiResponse(description="Invalid parameters or unknown location"),
    422: OpenApiResponse(description="Outside the US, no road connection, or no fuel in range"),
    429: OpenApiResponse(description="Too many requests from this client"),
    503: OpenApiResponse(description="Routing provider unavailable"),
}
_SUMMARY = "Plan the cheapest fuel stops between two US locations"


class RouteView(APIView):
    @extend_schema(parameters=[RouteQuery], responses=_RESPONSES, summary=_SUMMARY)
    def get(self, request: Request) -> Response | HttpResponse:
        return self._handle(request, request.query_params)

    @extend_schema(request=RouteQuery, responses=_RESPONSES, summary=_SUMMARY)
    def post(self, request: Request) -> Response | HttpResponse:
        return self._handle(request, request.data)

    def _handle(self, request: Request, data: Any) -> Response | HttpResponse:
        q = RouteQuery(data=data)
        if not q.is_valid():
            return _error(400, "invalid_request", "invalid parameters", fields=q.errors)
        v = q.validated_data
        planner = wiring.planner()
        try:
            trip = planner.plan(
                TripRequest(
                    start=v["start"],
                    finish=v["finish"],
                    start_fuel_fraction=v["start_fuel"],
                    max_stops=v.get("max_stops"),
                    corridor_mi=v["corridor_mi"],
                    stop_penalty_usd=v["stop_penalty_usd"],
                    detour_mode=v["detour_mode"],
                    stay_in_us=v["stay_in_us"],
                    avoid_ferries=v["avoid_ferries"],
                    vehicle=v["vehicle"],
                )
            )
        except LocationError as e:
            return _error(400, "invalid_location", str(e))
        except OutsideUSA as e:
            return _error(422, "outside_usa", str(e))
        except Infeasible as e:
            return _error(
                422,
                "no_fuel_in_range",
                str(e),
                gap_start_mi=round(e.gap_start_mi, 1),
                gap_end_mi=round(e.gap_end_mi, 1),
            )
        except TooFewStops as e:
            return _error(422, "max_stops_too_low", str(e), min_stops_needed=e.needed)
        except (NoRoute, PointNotRoutable) as e:
            return _error(422, "no_drivable_route", str(e))
        except RouteTooLong as e:
            return _error(422, "route_too_long", str(e))
        except Unavailable as e:
            log.warning("upstream unavailable: %s", e)
            return _error(503, "upstream_unavailable", "routing provider is unavailable, try again")

        # The map page decodes the polyline itself, so it always gets the small form.
        geometry = "polyline" if v["format"] == "html" else v["geometry"]
        body = trip_to_json(trip, planner.stations, geometry)
        if v["format"] == "html":
            return render(request._request, "routing/map.html", {"trip": body}, status=200)
        return Response(body)

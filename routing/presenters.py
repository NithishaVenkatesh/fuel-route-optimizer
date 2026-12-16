"""Shape a Trip into the public JSON response."""

from __future__ import annotations

from typing import Any

from routing.data.stations import StationStore
from routing.services.planner import FEWER_STOPS_USD, Trip
from routing.upstream import polyline_encode


def trip_to_json(trip: Trip, store: StationStore, geometry: str = "polyline") -> dict[str, Any]:
    r = trip.route
    alt = trip.fewer_stops
    return {
        "start": {"label": trip.start.label, "lat": trip.start.lat, "lon": trip.start.lon},
        "finish": {"label": trip.finish.label, "lat": trip.finish.lat, "lon": trip.finish.lon},
        "distance_mi": round(r.distance_mi, 1),
        "duration_h": round(r.duration_s / 3600, 2),
        # Ferry crossings carry the car without burning fuel: (from, to) route miles.
        "ferry_mi": round(r.ferry_mi, 1),
        "ferries": [[round(a, 1), round(b, 1)] for a, b in trip.ferries],
        "fuel_stops": _stops(trip, store),
        "fuel": _fuel(trip),
        "fewer_stops_alternative": None
        if alt is None
        else {
            "stop_penalty_usd": FEWER_STOPS_USD,
            "extra_cost": str(alt.total_cost - trip.total_cost),
            "fuel_stops": _stops(alt, store),
            "fuel": _fuel(alt),
        },
        "route": _geometry(trip, geometry),
        "meta": {
            "external_calls": trip.calls.external_calls,
            "geocode_calls": trip.calls.geocode_calls,
            "directions_calls": trip.calls.directions_calls,
            "matrix_calls": trip.calls.matrix_calls,
            "cache_hits": trip.calls.cache_hits,
            "detour_mode": trip.detour_mode,
            "vehicle": trip.vehicle,
            "candidates_considered": trip.candidates_considered,
            "timings_ms": trip.timings_ms,
            "warnings": [*r.warnings, *trip.warnings],
        },
    }


def _geometry(trip: Trip, kind: str) -> dict[str, Any]:
    r = trip.route
    if kind == "geojson":
        coords = [
            [round(float(lo), 5), round(float(la), 5)] for la, lo in zip(r.lat, r.lon, strict=True)
        ]
        return {"geojson": {"type": "LineString", "coordinates": coords}}
    return {"polyline": polyline_encode.encode(r.lat, r.lon)}


def _fuel(trip: Trip) -> dict[str, str]:
    return {
        "purchased_gallons": str(trip.purchased_gallons),
        "purchased_cost": str(trip.purchased_cost),
        "starting_fuel_used_gallons": str(trip.starting_fuel_used_gallons),
        "starting_fuel_value": str(trip.starting_fuel_value),
        "starting_fuel_reference_price": str(trip.reference_price),
        "total_gallons": str(trip.total_gallons),
        "total_cost": str(trip.total_cost),
        "arrival_fuel_gallons": str(trip.arrival_fuel_gallons),
    }


def _stops(trip: Trip, store: StationStore) -> list[dict[str, Any]]:
    stops = []
    for n, s in enumerate(trip.stops, start=1):
        i = s.index
        stops.append(
            {
                "sequence": n,
                "opis_id": int(store.opis_id[i]),
                "name": store.name[i],
                "address": store.address[i],
                "city": store.city[i],
                "state": store.state[i],
                "country": store.country[i],
                "lat": round(float(store.lat[i]), 6),
                "lon": round(float(store.lon[i]), 6),
                "mile_marker": round(s.position_mi, 1),
                "offroute_mi": round(s.offroute_mi, 2),
                "detour_mi": round(s.detour_mi, 2),
                "detour_source": s.detour_source,
                "price_per_gallon": round(float(store.price[i]), 3),
                "price_range": [
                    round(float(store.price_min[i]), 3),
                    round(float(store.price_max[i]), 3),
                ],
                "gallons": str(s.gallons),
                "cost": str(s.cost),
                "location_method": store.method[i],
                "location_uncertainty_mi": float(store.uncertainty_mi[i]),
            }
        )
    return stops

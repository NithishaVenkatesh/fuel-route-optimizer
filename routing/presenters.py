"""Shape a Trip into the public JSON response."""

from __future__ import annotations

from typing import Any

from routing.data.stations import StationStore
from routing.services.planner import Trip
from routing.upstream import polyline_encode


def trip_to_json(trip: Trip, store: StationStore) -> dict[str, Any]:
    r = trip.route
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
    return {
        "start": {"label": trip.start.label, "lat": trip.start.lat, "lon": trip.start.lon},
        "finish": {"label": trip.finish.label, "lat": trip.finish.lat, "lon": trip.finish.lon},
        "distance_mi": round(r.distance_mi, 1),
        "duration_h": round(r.duration_s / 3600, 2),
        "fuel_stops": stops,
        "fuel": {
            "purchased_gallons": str(trip.purchased_gallons),
            "purchased_cost": str(trip.purchased_cost),
            "starting_fuel_used_gallons": str(trip.starting_fuel_used_gallons),
            "starting_fuel_value": str(trip.starting_fuel_value),
            "starting_fuel_reference_price": str(trip.reference_price),
            "total_gallons": str(trip.total_gallons),
            "total_cost": str(trip.total_cost),
            "arrival_fuel_gallons": str(trip.arrival_fuel_gallons),
        },
        "route": {
            "polyline": polyline_encode.encode(r.lat, r.lon),
            "geojson": {
                "type": "LineString",
                "coordinates": [
                    [round(float(lo), 5), round(float(la), 5)]
                    for la, lo in zip(r.lat, r.lon, strict=True)
                ],
            },
        },
        "meta": {
            "external_calls": trip.calls.external_calls,
            "geocode_calls": trip.calls.geocode_calls,
            "directions_calls": trip.calls.directions_calls,
            "matrix_calls": trip.calls.matrix_calls,
            "cache_hits": trip.calls.cache_hits,
            "detour_mode": trip.detour_mode,
            "candidates_considered": trip.candidates_considered,
            "timings_ms": trip.timings_ms,
            "warnings": [*r.warnings, *trip.warnings],
        },
    }

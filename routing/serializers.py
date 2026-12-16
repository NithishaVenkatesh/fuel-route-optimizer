from __future__ import annotations

from typing import Any

from django.conf import settings
from rest_framework import serializers

DETOUR_MODES = ["road", "estimate"]
VEHICLES = ["truck", "car"]


def tank_gallons() -> float:
    """The configured vehicle's tank: range / mpg (500 mi / 10 mpg = 50 gal)."""
    return float(settings.VEHICLE_RANGE_MI) / float(settings.VEHICLE_MPG)


class RouteQuery(serializers.Serializer[dict[str, Any]]):
    start = serializers.CharField(
        max_length=200,
        trim_whitespace=True,
        help_text=(
            'Where the trip starts, in the US: "lat,lon", a ZIP code, "City, ST" (also '
            '"City ST", "City, State", "City, ST 12345"), all resolved offline; or any '
            "free-text address, which is geocoded."
        ),
    )
    finish = serializers.CharField(
        max_length=200, trim_whitespace=True, help_text="Where the trip ends; same forms as start."
    )
    start_fuel = serializers.FloatField(
        required=False,
        min_value=0.0,
        max_value=1.0,
        help_text="Fraction of a tank at the start, 0 to 1. Default 1 (full).",
    )
    start_fuel_gal = serializers.FloatField(
        required=False,
        min_value=0.0,
        help_text="The same, in gallons (the tank holds 50). Not with start_fuel.",
    )
    max_stops = serializers.IntegerField(
        required=False,
        min_value=0,
        max_value=30,
        help_text=(
            "Most fuel stops allowed. The cheapest plan within the cap; if none exists, "
            "422 max_stops_too_low says how many the trip needs."
        ),
    )
    stop_penalty_usd = serializers.FloatField(
        required=False,
        default=0.0,
        min_value=0.0,
        max_value=100.0,
        help_text=(
            "Weigh each stop at this many dollars. 0 (default) is the cheapest plan; "
            "the response also offers a fewer-stops plan at $5 a stop."
        ),
    )
    corridor_mi = serializers.FloatField(
        required=False,
        default=3.0,
        min_value=0.25,
        max_value=15.0,
        help_text=(
            "How far off the route, in miles, a station may be (plus its placement "
            "uncertainty). Detours are charged as fuel."
        ),
    )
    detour_mode = serializers.ChoiceField(
        choices=DETOUR_MODES,
        required=False,
        default="road",
        help_text=(
            "road: measure the chosen stops' detours on the road network (one extra "
            "provider call, two at most). estimate: calibrated curve, no extra call."
        ),
    )
    stay_in_us = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Route without crossing a national border. Off by default: the fastest "
            "route between two US points can pass through Canada."
        ),
    )
    vehicle = serializers.ChoiceField(
        choices=VEHICLES,
        required=False,
        default="truck",
        help_text=(
            "truck (default): routed as a US tractor-trailer (13.5 ft, 80,000 lb), "
            "off truck-banned roads. car: the car profile."
        ),
    )
    avoid_ferries = serializers.BooleanField(
        required=False,
        default=False,
        help_text=(
            "Route by road only. Off by default; either way, ferry miles use no fuel "
            "and the response lists the crossings."
        ),
    )
    format = serializers.ChoiceField(
        choices=["json", "html"],
        required=False,
        default="json",
        help_text="json: the API response. html: an interactive map of the same plan.",
    )
    geometry = serializers.ChoiceField(
        choices=["polyline", "geojson"],
        required=False,
        default="polyline",
        help_text=(
            "polyline (default): Google encoded polyline, precision 5, about 6x smaller. "
            "geojson: a GeoJSON LineString instead. The route comes in one form, not both."
        ),
    )

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        if "start_fuel" in attrs and "start_fuel_gal" in attrs:
            raise serializers.ValidationError(
                "give start_fuel (fraction) or start_fuel_gal, not both"
            )
        if "start_fuel_gal" in attrs:
            tank = tank_gallons()
            if attrs["start_fuel_gal"] > tank:
                raise serializers.ValidationError(
                    {"start_fuel_gal": f"the tank holds {tank:g} gallons"}
                )
            attrs["start_fuel"] = attrs.pop("start_fuel_gal") / tank
        attrs.setdefault("start_fuel", 1.0)
        return attrs


# -- response shapes ----------------------------------------------------------------
# For the OpenAPI document only: responses are built by routing/presenters.py, and
# tests/test_ops.py checks that a real response has exactly these fields.


class PlaceOut(serializers.Serializer[dict[str, Any]]):
    # Declared here, not as class attributes: "label" is a Serializer attribute.
    def get_fields(self) -> dict[str, serializers.Field[Any, Any, Any, Any]]:
        return {
            "label": serializers.CharField(help_text="How the input was understood."),
            "lat": serializers.FloatField(),
            "lon": serializers.FloatField(),
        }


class StopOut(serializers.Serializer[dict[str, Any]]):
    sequence = serializers.IntegerField(help_text="1-based, in driving order.")
    opis_id = serializers.IntegerField(help_text="The station's id in the price sheet.")
    name = serializers.CharField()
    address = serializers.CharField(help_text="As printed in the price sheet.")
    city = serializers.CharField()
    state = serializers.CharField(help_text="US state or Canadian province code.")
    country = serializers.ChoiceField(choices=["US", "CA"])
    lat = serializers.FloatField()
    lon = serializers.FloatField()
    mile_marker = serializers.FloatField(help_text="Route miles from the start.")
    offroute_mi = serializers.FloatField(help_text="Straight line from the route.")
    detour_mi = serializers.FloatField(help_text="Extra miles driven, out and back.")
    detour_source = serializers.ChoiceField(
        choices=DETOUR_MODES,
        help_text="road: measured on the road network. estimate: the calibrated curve.",
    )
    price_per_gallon = serializers.FloatField(help_text="USD; median of the sheet's quotes.")
    price_range = serializers.ListField(
        child=serializers.FloatField(), help_text="[min, max] of the sheet's quotes."
    )
    gallons = serializers.CharField(help_text="Decimal string, 3 places.")
    cost = serializers.CharField(help_text="Decimal string, USD, 2 places.")
    location_method = serializers.CharField(
        help_text="How the station was placed (exit_poi, chain_store, exit, town, ...)."
    )
    location_uncertainty_mi = serializers.FloatField(
        help_text="95th-percentile placement error measured for that method."
    )


class FuelOut(serializers.Serializer[dict[str, Any]]):
    purchased_gallons = serializers.CharField()
    purchased_cost = serializers.CharField()
    starting_fuel_used_gallons = serializers.CharField()
    starting_fuel_value = serializers.CharField(
        help_text="Starting fuel burned, valued at the cheapest station near the start."
    )
    starting_fuel_reference_price = serializers.CharField()
    total_gallons = serializers.CharField(help_text="Fuel burned, detours included.")
    total_cost = serializers.CharField(help_text="purchased_cost + starting_fuel_value.")
    arrival_fuel_gallons = serializers.CharField(help_text="Left in the tank; not charged.")


class AlternativeOut(serializers.Serializer[dict[str, Any]]):
    stop_penalty_usd = serializers.FloatField()
    extra_cost = serializers.CharField(help_text="USD over the cheapest plan.")
    fuel_stops = StopOut(many=True)
    fuel = FuelOut()


class GeometryOut(serializers.Serializer[dict[str, Any]]):
    polyline = serializers.CharField(
        required=False, help_text="Google encoded polyline, precision 5 (geometry=polyline)."
    )
    geojson = serializers.DictField(
        required=False, help_text="GeoJSON LineString, [lon, lat] (geometry=geojson)."
    )


class MetaOut(serializers.Serializer[dict[str, Any]]):
    external_calls = serializers.IntegerField(help_text="Provider calls this request made.")
    geocode_calls = serializers.IntegerField()
    directions_calls = serializers.IntegerField()
    matrix_calls = serializers.IntegerField()
    cache_hits = serializers.ListField(child=serializers.CharField())
    detour_mode = serializers.ChoiceField(choices=DETOUR_MODES)
    vehicle = serializers.ChoiceField(choices=VEHICLES)
    candidates_considered = serializers.IntegerField(
        help_text="Stations within the corridor that the optimiser weighed."
    )
    timings_ms = serializers.DictField(child=serializers.FloatField())
    warnings = serializers.ListField(
        child=serializers.CharField(),
        help_text="Borders crossed, ferries, estimated detours, truck access, snapped points.",
    )


class TripOut(serializers.Serializer[dict[str, Any]]):
    start = PlaceOut()
    finish = PlaceOut()
    distance_mi = serializers.FloatField(help_text="Route length, ferries included.")
    duration_h = serializers.FloatField()
    ferry_mi = serializers.FloatField(help_text="Miles carried by ferry; they burn no fuel.")
    ferries = serializers.ListField(
        child=serializers.ListField(child=serializers.FloatField()),
        help_text="[from, to] route miles of each ferry crossing.",
    )
    fuel_stops = StopOut(many=True)
    fuel = FuelOut()
    fewer_stops_alternative = AlternativeOut(
        allow_null=True, help_text="The plan at $5 a stop, when it has fewer stops."
    )
    route = GeometryOut()
    meta = MetaOut()


class ErrorBody(serializers.Serializer[dict[str, Any]]):
    code = serializers.CharField()
    message = serializers.CharField()


class ErrorOut(serializers.Serializer[dict[str, Any]]):
    error = ErrorBody(
        help_text="Some codes add fields: gap_start_mi/gap_end_mi (no_fuel_in_range), "
        "min_stops_needed (max_stops_too_low), fields (invalid_request)."
    )

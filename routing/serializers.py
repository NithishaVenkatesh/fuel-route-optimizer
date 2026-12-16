from __future__ import annotations

from typing import Any

from django.conf import settings
from rest_framework import serializers


def tank_gallons() -> float:
    """The configured vehicle's tank: range / mpg (500 mi / 10 mpg = 50 gal)."""
    return float(settings.VEHICLE_RANGE_MI) / float(settings.VEHICLE_MPG)


class RouteQuery(serializers.Serializer[dict[str, Any]]):
    start = serializers.CharField(max_length=200, trim_whitespace=True)
    finish = serializers.CharField(max_length=200, trim_whitespace=True)
    start_fuel = serializers.FloatField(required=False, min_value=0.0, max_value=1.0)
    start_fuel_gal = serializers.FloatField(required=False, min_value=0.0)
    max_stops = serializers.IntegerField(required=False, min_value=0, max_value=30)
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
        required=False, default=3.0, min_value=0.25, max_value=15.0
    )
    detour_mode = serializers.ChoiceField(
        choices=["road", "estimate"],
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
        choices=["truck", "car"],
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
    format = serializers.ChoiceField(choices=["json", "html"], required=False, default="json")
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

"""Turn a user-supplied start/finish string into a point, offline where possible.

Accepted forms, in the order we try them:
  "41.8781,-87.6298"   latitude,longitude             -> no external call
  "60601" / "60601-1234" ZIP code (Census ZCTA centroid) -> no external call
  "Chicago, IL"        city + state (Census/GeoNames)  -> no external call
  anything else        free text, resolved later by the geocoding API
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache

import shapely

from routing.data.prices import CANADIAN_PROVINCES

from .places import DATA_DIR, PlaceIndex, default_index

_STATE_CODES = """
AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT
NE NV NH NJ NM NY NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY
"""
US_STATES = frozenset(_STATE_CODES.split())
_FOREIGN = re.compile(r",\s*(canada|mexico|m[eé]xico)\s*$", re.IGNORECASE)
_LATLON = re.compile(r"^\s*([-+]?\d{1,3}(?:\.\d+)?)\s*,\s*([-+]?\d{1,3}(?:\.\d+)?)\s*$")
_ZIP = re.compile(r"^\s*(\d{5})(?:-\d{4})?\s*$")
_CITY_STATE = re.compile(r"^\s*(.+?)\s*,\s*([A-Za-z]{2})\s*(?:,\s*(?:USA?|United States))?\s*$")


class LocationError(ValueError):
    """The input can't be understood as a location (HTTP 400)."""


class OutsideUSA(ValueError):
    """The location is understood but not in the United States (HTTP 422)."""


@dataclass(frozen=True, slots=True)
class Point:
    lat: float
    lon: float
    label: str
    source: str  # coords | zip | place | geocoder


@dataclass(frozen=True, slots=True)
class FreeText:
    text: str


@cache
def _usa() -> shapely.Geometry:
    geom = shapely.from_wkb((DATA_DIR / "us_boundary.wkb").read_bytes())
    shapely.prepare(geom)
    return geom


def in_usa(lat: float, lon: float) -> bool:
    return bool(shapely.contains_xy(_usa(), lon, lat))


def require_usa(p: Point) -> Point:
    if not in_usa(p.lat, p.lon):
        raise OutsideUSA(f"{p.label} is not in the United States")
    return p


def parse_endpoint(text: str, places: PlaceIndex | None = None) -> Point | FreeText:
    if not text or not text.strip():
        raise LocationError("location is empty")
    if len(text) > 200:
        raise LocationError("location is too long")
    places = places or default_index()

    if m := _LATLON.match(text):
        lat, lon = float(m.group(1)), float(m.group(2))
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise LocationError("coordinates must be 'latitude,longitude' in degrees")
        return require_usa(Point(lat, lon, f"{lat:.5f},{lon:.5f}", "coords"))

    if m := _ZIP.match(text):
        place = places.zip(m.group(1))
        if place is None:
            raise LocationError(f"unknown ZIP code {m.group(1)}")
        return require_usa(Point(place.lat, place.lon, m.group(1), "zip"))

    # "Toronto, ON" must not be quietly geocoded to Toronto, Ohio.
    if (m := _CITY_STATE.match(text)) and m.group(2).upper() in CANADIAN_PROVINCES:
        raise OutsideUSA(f"{text.strip()} is in Canada, not the United States")
    if _FOREIGN.search(text):
        raise OutsideUSA(f"{text.strip()} is not in the United States")

    if (m := _CITY_STATE.match(text)) and m.group(2).upper() in US_STATES:
        city, state = m.group(1), m.group(2).upper()
        place = places.city(city, state)
        if place is not None:
            return require_usa(Point(place.lat, place.lon, f"{city.strip()}, {state}", "place"))

    return FreeText(text.strip())

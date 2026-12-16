"""Turn a user-supplied start/finish string into a point, offline where possible.

Accepted forms, in the order we try them:
  "41.8781,-87.6298"   latitude,longitude             -> no external call
  "60601" / "60601-1234" ZIP code (Census ZCTA centroid) -> no external call
  "Chicago, IL"        city + state (Census/GeoNames)  -> no external call; also
                       "Chicago IL", "Chicago, Illinois", "Chicago, IL 60601",
                       "Chicago, IL, USA"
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
_STATE_NAMES = {
    "ALABAMA": "AL", "ALASKA": "AK", "ARIZONA": "AZ", "ARKANSAS": "AR", "CALIFORNIA": "CA",
    "COLORADO": "CO", "CONNECTICUT": "CT", "DELAWARE": "DE", "DISTRICT OF COLUMBIA": "DC",
    "FLORIDA": "FL", "GEORGIA": "GA", "HAWAII": "HI", "IDAHO": "ID", "ILLINOIS": "IL",
    "INDIANA": "IN", "IOWA": "IA", "KANSAS": "KS", "KENTUCKY": "KY", "LOUISIANA": "LA",
    "MAINE": "ME", "MARYLAND": "MD", "MASSACHUSETTS": "MA", "MICHIGAN": "MI",
    "MINNESOTA": "MN", "MISSISSIPPI": "MS", "MISSOURI": "MO", "MONTANA": "MT",
    "NEBRASKA": "NE", "NEVADA": "NV", "NEW HAMPSHIRE": "NH", "NEW JERSEY": "NJ",
    "NEW MEXICO": "NM", "NEW YORK": "NY", "NORTH CAROLINA": "NC", "NORTH DAKOTA": "ND",
    "OHIO": "OH", "OKLAHOMA": "OK", "OREGON": "OR", "PENNSYLVANIA": "PA",
    "PUERTO RICO": "PR", "RHODE ISLAND": "RI", "SOUTH CAROLINA": "SC", "SOUTH DAKOTA": "SD",
    "TENNESSEE": "TN", "TEXAS": "TX", "UTAH": "UT", "VERMONT": "VT", "VIRGINIA": "VA",
    "WASHINGTON": "WA", "WEST VIRGINIA": "WV", "WISCONSIN": "WI", "WYOMING": "WY",
}  # fmt: skip
_TRAILING_COUNTRY = re.compile(
    r",?\s*(?:USA?|U\.S\.(?:A\.)?|UNITED STATES(?: OF AMERICA)?)\s*$", re.IGNORECASE
)
_TRAILING_ZIP = re.compile(r"\s+\d{5}(?:-\d{4})?\s*$")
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

    for city, state in _city_state_splits(text):
        place = places.city(city, state)
        if place is not None:
            return require_usa(Point(place.lat, place.lon, f"{city}, {state}", "place"))

    return FreeText(text.strip())


def _city_state_splits(text: str) -> list[tuple[str, str]]:
    """Ways to read text as "<city> <state>", most explicit first.

    Only a known city counts, so a street address ("1600 Pennsylvania Ave NW,
    Washington, DC") never matches: its city part is not a place name.
    """
    t = " ".join(text.split())
    t = _TRAILING_ZIP.sub("", _TRAILING_COUNTRY.sub("", t)).strip(" ,")
    if "," in t:
        city, state = (p.strip() for p in t.rsplit(",", 1))
        code = _state_code(state)
        return [(city, code)] if code and city and "," not in city else []
    words = t.split()
    out = []
    for n in (1, 2, 3):  # "NY", "New York", "District of Columbia"
        if len(words) <= n:
            break
        code = _state_code(" ".join(words[-n:]), allow_code=n == 1)
        if code:
            out.append((" ".join(words[:-n]), code))
    return out


def _state_code(text: str, allow_code: bool = True) -> str | None:
    s = text.upper().rstrip(".")
    if allow_code and s in US_STATES:
        return s
    return _STATE_NAMES.get(s)

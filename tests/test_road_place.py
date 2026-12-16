"""Road placement on a synthetic town: US-79 runs north-south, FM-485 east-west,
crossing 2 mi east of the town centre; a county road ends 1 mi short of FM-485."""

import pytest

from routing.geo.corridor import haversine_mi
from routing.geo.pois import Poi, PoiIndex, name_tokens
from routing.geo.road_place import RoadIndex, place
from routing.geo.roads import parse_address

TOWN = (31.0, -96.0)
MI_LAT = 1 / 69.0
MI_LON = 1 / (69.0 * 0.857)  # cos(31 deg)
X_LON = TOWN[1] + 2 * MI_LON  # US-79 runs along this meridian


def at(north_mi, east_mi):
    """A point this many miles north and east of the town centre."""
    return (TOWN[0] + north_mi * MI_LAT, TOWN[1] + east_mi * MI_LON)


def way(ref="", name="", coords=()):
    return {"ref": ref, "name": name, "coords": [list(c) for c in coords]}


ROADS = RoadIndex(
    [
        way("US 79;TX 6", coords=[at(-10, 2), at(10, 2)]),
        way("FM 485", coords=[at(0, -8), at(0, 8)]),
        way("CR 115", coords=[at(1, 5), at(1, 8)]),  # ends 3 mi east of US-79
        way(name="South Western Avenue", coords=[at(-3, -1), at(3, -1)]),
        # A different US-79 far away must never be used.
        way("US 79", coords=[at(40, 0), at(41, 0)]),
    ]
)


def pois(*items):
    return PoiIndex(Poi(lat, lon, name_tokens(label), frozenset()) for lat, lon, label in items)


def miles(a, b):
    import numpy as np

    return float(haversine_mi(np.array(a[0]), np.array(a[1]), np.array(b[0]), np.array(b[1])))


def test_crossing_of_the_named_roads():
    p = place(parse_address("US-79/SR-6 & FM-485"), TOWN, "SHELL", ROADS, pois())
    assert p.method == "crossing"
    assert miles((p.lat, p.lon), (TOWN[0], X_LON)) < 0.05


def test_same_brand_forecourt_at_the_crossing_wins():
    at = (TOWN[0] + 0.05 * MI_LAT, X_LON + 0.05 * MI_LON)
    other = (TOWN[0] - 0.05 * MI_LAT, X_LON - 0.05 * MI_LON)
    p = place(
        parse_address("US-79 & FM-485"),
        TOWN,
        "SHELL #12",
        ROADS,
        pois((*other, "Exxon"), (*at, "Shell")),
    )
    assert p.method == "crossing_poi" and (p.lat, p.lon) == pytest.approx(at)


def test_only_forecourt_at_the_crossing_is_taken_even_unbranded():
    at = (TOWN[0] + 0.05 * MI_LAT, X_LON)
    p = place(parse_address("US-79 & FM-485"), TOWN, "TOWN FUEL", ROADS, pois((*at, "")))
    assert p.method == "crossing_poi"


def test_two_unbranded_forecourts_at_a_crossing_are_not_guessed():
    a = (TOWN[0] + 0.05 * MI_LAT, X_LON)
    b = (TOWN[0] - 0.05 * MI_LAT, X_LON)
    p = place(
        parse_address("US-79 & FM-485"),
        TOWN,
        "TOWN FUEL",
        ROADS,
        pois((*a, "Exxon"), (*b, "Valero")),
    )
    assert p.method == "crossing"


def test_roads_that_do_not_meet_fall_back_to_one_road():
    # CR 115 stops 3 mi short of US-79: too far to call a crossing. Falls back to a road.
    p = place(parse_address("US-79 & CR-115"), TOWN, "X", ROADS, pois())
    assert p.method == "road"


def test_single_road_uses_the_only_same_brand_forecourt_on_it():
    on = (TOWN[0] + 1.5 * MI_LAT, X_LON + 0.03 * MI_LON)
    off = (TOWN[0] + 1.5 * MI_LAT, X_LON + 1.0 * MI_LON)  # same brand, not on US-79
    p = place(
        parse_address("US-79"), TOWN, "MAVERIK #5", ROADS, pois((*on, "Maverik"), (*off, "Maverik"))
    )
    assert p.method == "road_poi" and (p.lat, p.lon) == pytest.approx(on)


def test_single_road_with_two_same_brand_forecourts_is_not_guessed():
    a = (TOWN[0] + 1.5 * MI_LAT, X_LON)
    b = (TOWN[0] - 3.0 * MI_LAT, X_LON)
    p = place(
        parse_address("US-79"), TOWN, "MAVERIK", ROADS, pois((*a, "Maverik"), (*b, "Maverik"))
    )
    assert p.method == "road"
    assert miles((p.lat, p.lon), (TOWN[0], X_LON)) < 0.05  # nearest point to town


def test_street_names_are_matched():
    p = place(parse_address("S WESTERN AVE & FM-485"), TOWN, "X", ROADS, pois())
    assert p.method == "crossing"
    assert miles((p.lat, p.lon), (TOWN[0], TOWN[1] - MI_LON)) < 0.05


def test_roads_far_from_the_town_are_ignored():
    far_town = (TOWN[0] + 40.5 * MI_LAT, TOWN[1] + 30 * MI_LON)  # 30 mi from the far US-79
    assert place(parse_address("US-79"), far_town, "X", ROADS, pois()) is None


def test_unknown_road_is_none():
    assert place(parse_address("SR-999"), TOWN, "X", ROADS, pois()) is None


def test_a_mapping_gap_under_150_m_still_counts_as_a_crossing():
    # SR-21 stops 0.05 mi (80 m) short of US-79, as OSM ways sometimes do.
    roads = RoadIndex(
        [
            way("US 79", coords=[at(-10, 2), at(10, 2)]),
            way("SR 21", coords=[at(3, -5), at(3, 2 - 0.05)]),
        ]
    )
    p = place(parse_address("US-79 & SR-21"), TOWN, "X", roads, pois())
    assert p.method == "crossing"
    assert miles((p.lat, p.lon), at(3, 2)) < 0.05
    # 0.2 mi (320 m) short is a different road layout, not a gap.
    roads = RoadIndex(
        [
            way("US 79", coords=[at(-10, 2), at(10, 2)]),
            way("SR 21", coords=[at(3, -5), at(3, 2 - 0.2)]),
        ]
    )
    assert place(parse_address("US-79 & SR-21"), TOWN, "X", roads, pois()).method == "road"

import csv
import io
import json

import pytest
from django.core.management import call_command

from routing.data.prices import StationPrice
from routing.geo.exits import ExitIndex
from routing.geo.locate import UNCERTAINTY, locate_station
from routing.geo.places import default_index
from routing.geo.pois import PoiIndex
from routing.geo.road_place import RoadIndex


def sp(opis_id, name, address, city, state):
    return StationPrice(opis_id, name, address, city, state, "US", 3.5, 3.5, 3.5, 1)


@pytest.fixture
def exits():
    idx = ExitIndex()
    idx.add_state(
        "AZ",
        [
            {"type": "way", "id": 1, "tags": {"ref": "I 8"}},
            {"type": "way", "id": 1, "nodes": [10]},
            {"type": "node", "id": 10, "lat": 32.935, "lon": -112.680, "tags": {"ref": "119"}},
            {"type": "way", "id": 2, "tags": {"ref": "I 10"}},
            {"type": "way", "id": 2, "nodes": [20]},
            # Exit 1 on I-10 in AZ is in Phoenix, far from Gila Bend.
            {"type": "node", "id": 20, "lat": 33.45, "lon": -112.07, "tags": {"ref": "1"}},
        ],
    )
    return idx


@pytest.fixture
def pois():
    return PoiIndex.from_overpass(
        [
            {
                "type": "node",
                "lat": 32.930,
                "lon": -112.673,
                "tags": {"brand": "Pilot", "name": "Pilot"},
            },
            {
                "type": "node",
                "lat": 44.019,
                "lon": -90.503,
                "tags": {"name": "Kwik Trip", "ref": "796"},
            },
        ]
    )


def test_exit_refined_to_forecourt(exits, pois):
    x = locate_station(
        sp(1, "PILOT #1243", "I-8, EXIT 119 & SR-85", "Gila Bend", "AZ"),
        default_index(),
        exits,
        pois,
        {},
    )
    assert (x.method, x.lat, x.lon) == ("exit_poi", 32.930, -112.673)


def test_exit_without_forecourt(exits, pois):
    x = locate_station(
        sp(1, "BOB'S", "I-8, EXIT 119", "Gila Bend", "AZ"), default_index(), exits, pois, {}
    )
    assert x.method == "exit" and x.uncertainty_mi == UNCERTAINTY["exit"]


def test_exit_far_from_town_is_rejected(exits, pois):
    # Address says I-10 exit 1 but the town is Gila Bend, 60+ mi away: don't trust it.
    x = locate_station(
        sp(1, "BOB'S", "I-10, EXIT 1", "Gila Bend", "AZ"), default_index(), exits, pois, {}
    )
    assert x.method == "town"


def test_store_number_then_town(exits, pois):
    places = default_index()
    x = locate_station(
        sp(2, "KWIK TRIP #796", "I-94 & US-12", "Tomah", "WI"), places, exits, pois, {}
    )
    assert x.method == "poi_store"
    y = locate_station(sp(3, "ACME FUEL", "US-12", "Tomah", "WI"), places, exits, pois, {})
    assert y.method == "town" and y.uncertainty_mi == UNCERTAINTY["town"]


def test_override_wins(exits, pois):
    x = locate_station(
        sp(4, "X", "I-8, EXIT 119", "Gila Bend", "AZ"),
        default_index(),
        exits,
        pois,
        {4: (1.0, 2.0, 5.0)},
    )
    assert (x.method, x.lat, x.uncertainty_mi) == ("override", 1.0, 5.0)


def test_unknown_town_is_unlocated(exits, pois):
    x = locate_station(
        sp(5, "X", "US-1", "Nowhereville Zzz", "AZ"), default_index(), exits, pois, {}
    )
    assert x.method == "unlocated" and x.lat is None


def test_command_end_to_end_is_deterministic(tmp_path):
    prices = tmp_path / "prices.csv"
    with prices.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(
            [
                "OPIS Truckstop ID",
                "Truckstop Name",
                "Address",
                "City",
                "State",
                "Rack ID",
                "Retail Price",
            ]
        )
        w.writerow([1, "PILOT #1243", "I-8, EXIT 119", "Gila Bend", "AZ", 930, 3.899])
        w.writerow([2, "ACME", "US-12", "Tomah", "WI", 1, 3.2])
    exits_dir = tmp_path / "exits"
    exits_dir.mkdir()
    (exits_dir / "AZ.json").write_text(
        json.dumps(
            {
                "elements": [
                    {"type": "way", "id": 1, "tags": {"ref": "I 8"}},
                    {"type": "way", "id": 1, "nodes": [10]},
                    {
                        "type": "node",
                        "id": 10,
                        "lat": 32.935,
                        "lon": -112.68,
                        "tags": {"ref": "119"},
                    },
                ]
            }
        )
    )
    fuel = tmp_path / "fuel.json"
    fuel.write_text(json.dumps({"elements": []}))
    out1, out2 = tmp_path / "a.csv", tmp_path / "b.csv"
    for out in (out1, out2):
        call_command(
            "build_stations",
            exits_dir=exits_dir, osm_fuel=fuel, prices=prices,
            overrides=tmp_path / "none.csv", out=out, stdout=io.StringIO(),
        )  # fmt: skip
    assert out1.read_bytes() == out2.read_bytes()
    rows = list(csv.DictReader(out1.open()))
    assert [r["method"] for r in rows] == ["exit", "town"]


# -- road-based tiers -------------------------------------------------------------


# Hearne, TX (town point from the offline index). US-79 runs N-S through it and
# FM-485 E-W; they cross 1 mi east of the town point.
HEARNE = default_index().city("Hearne", "TX")
MI_LAT, MI_LON = 1 / 69.0, 1 / (69.0 * 0.86)


def _at(n, e):
    return (HEARNE.lat + n * MI_LAT, HEARNE.lon + e * MI_LON)


def _roads():
    return RoadIndex(
        [
            {"ref": "US 79", "name": "", "coords": [list(_at(-8, 1)), list(_at(8, 1))]},
            {"ref": "FM 485", "name": "", "coords": [list(_at(0, -8)), list(_at(0, 8))]},
        ]
    )


def _pois(*items):
    return PoiIndex.from_overpass(
        [{"type": "node", "lat": la, "lon": lo, "tags": {"name": nm}} for la, lo, nm in items]
    )


def test_forecourt_at_the_crossing_beats_a_same_name_match(exits):
    at_crossing = _at(0.03, 1.03)
    elsewhere = _at(3, -3)  # a second "Shell" in town makes the name ambiguous
    pois = _pois((*at_crossing, "Shell"), (*elsewhere, "Shell"))
    x = locate_station(
        sp(7, "SHELL", "US-79 & FM-485", "Hearne", "TX"), default_index(), exits, pois, {}, _roads()
    )
    assert x.method == "crossing_poi" and (x.lat, x.lon) == pytest.approx(at_crossing)
    assert x.uncertainty_mi == UNCERTAINTY["crossing_poi"]


def test_unique_name_beats_a_bare_crossing_point(exits):
    shop = _at(2, 2)  # the only "Molly's" in town, not at the crossing
    pois = _pois((*shop, "Mollys Food"))
    x = locate_station(
        sp(8, "MOLLYS FOOD & FUEL", "US-79 & FM-485", "Hearne", "TX"),
        default_index(),
        exits,
        pois,
        {},
        _roads(),
    )
    assert x.method == "poi_name"


def test_bare_crossing_point_beats_the_town_centre(exits):
    x = locate_station(
        sp(9, "ACI TRUCK STOP", "US-79 & FM-485", "Hearne", "TX"),
        default_index(),
        exits,
        _pois(),
        {},
        _roads(),
    )
    assert x.method == "crossing" and x.uncertainty_mi == UNCERTAINTY["crossing"]
    assert (x.lat, x.lon) == pytest.approx(_at(0, 1), abs=0.002)


def test_nearest_point_of_a_road_is_not_used(exits):
    # One road, no forecourt on it: measured as no better than the town point.
    x = locate_station(
        sp(10, "ACI TRUCK STOP", "US-79", "Hearne", "TX"),
        default_index(),
        exits,
        _pois(),
        {},
        _roads(),
    )
    assert x.method == "town"


def test_without_road_data_the_old_tiers_apply(exits):
    x = locate_station(
        sp(11, "ACI TRUCK STOP", "US-79 & FM-485", "Hearne", "TX"),
        default_index(),
        exits,
        _pois(),
        {},
    )
    assert x.method == "town"


# -- the chains' own store locators (AllThePlaces) ---------------------------------


def _atp(lat, lon, name, ref="", brand=None, country="US"):
    props = {"name": name, "brand": brand or name, "ref": ref, "addr:country": country}
    return {
        "type": "Feature",
        "properties": props,
        "geometry": {"type": "Point", "coordinates": [lon, lat]},
    }


def test_alltheplaces_store_numbers_are_read_from_ref():
    idx = PoiIndex.from_alltheplaces(
        [
            _atp(44.0, -90.5, "Kwik Trip", ref="796"),
            _atp(43.0, -90.0, "Casey's", ref="4464_fuel", brand="Casey's General Store"),
            _atp(43.0, -90.0, "Casey's", ref="4464_store", brand="Casey's General Store"),
            _atp(35.0, -97.0, "QuikTrip", ref="https://locations.quiktrip.com/#1018998319"),
            _atp(45.0, -75.0, "Circle K", ref="0042", country="CA"),
            _atp(51.5, -0.1, "Shell", ref="12", country="GB"),
            {"type": "Feature", "properties": {"name": "No point"}, "geometry": None},
        ]
    )
    assert idx.by_store_number(44.0, -90.5, "KWIK TRIP #796") == (44.0, -90.5)
    assert idx.by_store_number(43.0, -90.0, "CASEYS #4464") == (43.0, -90.0)
    assert len(idx.near(43.0, -90.0, 0.1)) == 1  # shop + fuel island listed once
    # A URL is not a store number; a Canadian store keeps its number without zeros.
    assert idx.by_store_number(35.0, -97.0, "QUIKTRIP #1018998319") is None
    assert idx.by_store_number(45.0, -75.0, "CIRCLE K #42") == (45.0, -75.0)
    assert idx.near(51.5, -0.1, 5) == []  # outside the US and Canada


def test_stripes_stores_are_found_in_seven_elevens_locator():
    idx = PoiIndex.from_alltheplaces([_atp(31.3, -102.5, "7-Eleven", ref="42498_SHOP")])
    assert idx.by_store_number(31.3, -102.5, "STRIPES 7FLEET #42498") == (31.3, -102.5)


GILA_BEND = (32.9478, -112.7168)


def test_chain_store_number_beats_a_bare_exit(exits, pois):
    chains = PoiIndex.from_alltheplaces([_atp(32.94, -112.69, "Love's", ref="321")])
    x = locate_station(
        sp(1, "LOVES TRAVEL STOP #321", "I-8, EXIT 119", "Gila Bend", "AZ"),
        default_index(), exits, pois, {}, None, chains,
    )  # fmt: skip
    assert (x.method, x.lat, x.lon) == ("chain_store", 32.94, -112.69)
    assert x.uncertainty_mi == UNCERTAINTY["chain_store"]


def test_osm_forecourt_at_the_exit_still_wins(exits, pois):
    chains = PoiIndex.from_alltheplaces([_atp(32.94, -112.69, "Pilot", ref="1243")])
    x = locate_station(
        sp(1, "PILOT #1243", "I-8, EXIT 119", "Gila Bend", "AZ"),
        default_index(), exits, pois, {}, None, chains,
    )  # fmt: skip
    assert x.method == "exit_poi"


def test_only_store_of_the_brand_near_town(exits, pois):
    lat, lon = GILA_BEND[0] + 0.01, GILA_BEND[1]
    one = PoiIndex.from_alltheplaces([_atp(lat, lon, "Allsup's", ref="4631")])
    x = locate_station(
        sp(1, "ALLSUPS CONVENIENCE STORE #2159", "SR-85", "Gila Bend", "AZ"),
        default_index(), exits, pois, {}, None, one,
    )  # fmt: skip
    assert (x.method, x.lat, x.lon) == ("chain_unique", lat, lon)

    two = PoiIndex.from_alltheplaces(
        [_atp(lat, lon, "Allsup's", ref="4631"), _atp(lat - 0.03, lon, "Allsup's", ref="4636")]
    )
    y = locate_station(
        sp(1, "ALLSUPS CONVENIENCE STORE #2159", "SR-85", "Gila Bend", "AZ"),
        default_index(), exits, pois, {}, None, two,
    )  # fmt: skip
    assert y.method == "town"  # two candidates: not guessed


def test_command_reads_a_chains_dir(tmp_path, exits):
    (tmp_path / "exits").mkdir()
    (tmp_path / "fuel.json").write_text(json.dumps({"elements": []}))
    chains = tmp_path / "chains"
    chains.mkdir()
    (chains / "kwik_trip.geojson").write_text(
        json.dumps(
            {"type": "FeatureCollection", "features": [_atp(44.02, -90.50, "Kwik Trip", ref="796")]}
        )
    )
    prices = tmp_path / "prices.csv"
    prices.write_text(
        "OPIS Truckstop ID,Truckstop Name,Address,City,State,Rack ID,Retail Price\n"
        "1,KWIK TRIP #796,SR-13,Tomah,WI,1,3.1\n"
    )
    out = tmp_path / "stations.csv"
    call_command(
        "build_stations", exits_dir=tmp_path / "exits", osm_fuel=tmp_path / "fuel.json",
        chains_dir=chains, prices=prices, overrides=tmp_path / "none.csv", out=out,
        stdout=io.StringIO(),
    )  # fmt: skip
    (row,) = csv.DictReader(out.open())
    assert (row["method"], row["lat"], row["lon"]) == ("chain_store", "44.020000", "-90.500000")

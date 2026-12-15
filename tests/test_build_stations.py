import csv
import io
import json

import pytest
from django.core.management import call_command

from routing.data.prices import StationPrice
from routing.geo.exits import ExitIndex
from routing.geo.locate import locate_station
from routing.geo.places import default_index
from routing.geo.pois import PoiIndex


def sp(opis_id, name, address, city, state):
    return StationPrice(opis_id, name, address, city, state, "US", 0, 3.5, 3.5, 3.5, 1)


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
    assert x.method == "exit" and x.uncertainty_mi == 0.5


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
    assert y.method == "town" and y.uncertainty_mi == 10.0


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

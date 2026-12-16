import pytest

from routing.geo.exits import ExitIndex, address_roads, road_number


def way(id_, ref, nodes):
    return [
        {"type": "way", "id": id_, "tags": {"ref": ref}},
        {"type": "way", "id": id_, "nodes": nodes},
    ]


def node(id_, ref, lat, lon):
    return {
        "type": "node",
        "id": id_,
        "lat": lat,
        "lon": lon,
        "tags": {"highway": "motorway_junction", "ref": ref},
    }


@pytest.fixture
def idx():
    i = ExitIndex()
    i.add_state(
        "OK",
        [
            *way(1, "I 44", [10, 11]),  # northbound carriageway
            *way(2, "I 44;US 69", [12]),  # southbound, multiplexed
            *way(3, "US 69", [20]),
            node(10, "283", 36.40, -95.10),
            node(12, "283", 36.42, -95.12),  # same exit, other side
            node(11, "289A", 36.50, -95.00),
            node(20, "283", 30.00, -90.00),  # exit 283 on a different road
            node(99, "300", 0.0, 0.0),  # junction with no parent way: ignored
        ],
    )
    i.add_state("MO", [*way(5, "I 44", [50]), node(50, "283", 38.0, -91.0)])
    return i


@pytest.mark.parametrize(
    ("text", "num"),
    [
        ("I-44", "44"),
        ("I 44", "44"),
        ("INTERSTATE 44", "44"),
        ("US-69", "69"),
        ("SR- 60", "60"),
        ("FL TURNPIKE", None),
    ],
)
def test_road_number(text, num):
    assert road_number(text) == num


@pytest.mark.parametrize(
    ("address", "roads"),
    [
        ("I-81, EXIT 273 & SR-703/SR-292", ["81", "703", "292"]),
        ("I-70, MM 209", ["70"]),
        ("I-94 EXIT 16", ["94"]),  # no comma between road and exit
        ("I-75 EXIT 414 & US-41", ["75", "41"]),
        ("RT 2 & I-65 EXIT 240", ["2", "65"]),
        ("I-80/I=90, MM 56 EB", ["80", "90"]),  # typo in the sheet
        ("I-90, EXIT MM29", ["90"]),
    ],
)
def test_address_roads(address, roads):
    assert address_roads(address) == roads


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("I-80 EX 360", "I-80 EXIT 360"),
        ("I-35 EXT 138C", "I-35 EXIT 138C"),
        ("I-77Exit 2", "I-77 EXIT 2"),
        ("US-30 EXIT-202", "US-30 EXIT 202"),
        ("1-40 EXIT 77", "I-40 EXIT 77"),
        ("I-44 (EASTBOUND)", "I-44 EASTBOUND"),
        ("CR 1-40", "CR 1-40"),  # a road numbered 1-40 is left alone after a prefix
    ],
)
def test_clean_address(raw, clean):
    from routing.geo.roads import clean_address

    assert clean_address(raw) == clean


def test_exit_without_comma_is_located(idx):
    assert idx.locate("OK", "I-44 EXIT 283") is not None


def test_exit_matches_both_carriageways_midpoint(idx):
    hit = idx.locate("OK", "I-44, EXIT 283 & US-69")
    assert hit and hit.method == "exit"
    assert (hit.lat, hit.lon) == pytest.approx((36.41, -95.11))


def test_suffix_letter_exit(idx):
    assert idx.locate("OK", "I-44, EXIT 289") is not None  # "289A" in OSM


def test_reused_exit_number_far_apart_needs_a_hint(idx):
    # US-69 exit 283 exists twice in this index, ~450 mi apart: never average them.
    assert idx.locate("OK", "US-69, EXIT 283") is None
    near_tulsa = idx.locate("OK", "US-69, EXIT 283", hint=(36.2, -95.9))
    near_south = idx.locate("OK", "US-69, EXIT 283", hint=(30.1, -90.1))
    assert near_tulsa and near_tulsa.lat == pytest.approx(36.42)
    assert near_south and near_south.lat == pytest.approx(30.0)


def test_other_road_does_not_borrow_an_interstate_exit():
    only_69 = ExitIndex()
    only_69.add_state("OK", [*way(3, "US 69", [20]), node(20, "283", 30.0, -90.0)])
    assert only_69.locate("OK", "US-69, EXIT 283").lat == 30.0
    assert only_69.locate("OK", "I-44, EXIT 283") is None


def test_state_scoped(idx):
    assert idx.locate("MO", "I-44, EXIT 283").lat == 38.0
    assert idx.locate("KS", "I-44, EXIT 283") is None


def test_mile_marker_uses_nearest_exit_within_tolerance(idx):
    hit = idx.locate("OK", "I-44, MM 287")
    assert hit and hit.method == "mile_marker" and hit.lat == 36.50
    assert idx.locate("OK", "I-44, MILE MARKER 400") is None


def test_unmatched_formats(idx):
    assert idx.locate("OK", "US-13 & US-40") is None
    assert idx.locate("OK", "I-44, EXIT 999") is None

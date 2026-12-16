import pytest

from routing.geo.roads import (
    RoadGroup,
    RoadRef,
    lookup_keys,
    normalise_street,
    osm_refs,
    parse_address,
    ref_key,
)


def g(*refs, street=None):
    return RoadGroup(refs=tuple(RoadRef(k, n) for k, n in refs), street=street)


@pytest.mark.parametrize(
    ("address", "groups"),
    [
        # "/" = one road under several numbers; "&" = roads that cross.
        ("US-79/SR-6 & FM-485", [g(("US", "79"), ("SR", "6")), g(("FM", "485"))]),
        ("US-83", [g(("US", "83"))]),
        ("SR-65/23", [g(("SR", "65"), ("SR", "23"))]),  # bare number inherits the kind
        ("US 169 & SR 266", [g(("US", "169")), g(("SR", "266"))]),
        ("US-43S", [g(("US", "43"))]),  # direction letter
        ("BUS US-36", [g(("US", "36"))]),
        ("HIGHWAY 69 & COBBLESTONE DR", [g(("ANY", "69")), g(street="COBBLESTONE DR")]),
        ("US-54 & S WESTERN AVE", [g(("US", "54")), g(street="S WESTERN AVE")]),
        ("SR-72 & CR-59", [g(("SR", "72")), g(("CR", "59"))]),
        ("CR-HH & I-44", [g(("CR", "HH")), g(("I", "44"))]),  # county letter codes
        ("I-35, EXIT, 61 & US-69", [g(("I", "35")), g(("US", "69"))]),
        ("I-270, EXIT 17A & US-80/US-79", [g(("I", "270")), g(("US", "80"), ("US", "79"))]),
        ("US-78 & EXIT #4", [g(("US", "78"))]),
        ("214 PLAINS HIGHWAY", [g(street="PLAINS HWY")]),
        ("ST 16, EXIT 213", [g(("SR", "16"))]),
        ("I=90 & SR-008", [g(("I", "90")), g(("SR", "8"))]),  # typo, leading zeros
        ("HWY 2 SOUTH", [g(("ANY", "2"))]),
        ("US 22 WEST", [g(("US", "22"))]),
        ("M-57", [g(("SR", "57"))]),
        ("NJTP, MM 5", [g(street="NEW JERSEY TPKE")]),
        ("NEW JERSEY TURNPIKE SOUTH MILEPOST 111.6", [g(street="NEW JERSEY TPKE")]),
        ("FL TURNPIKE, EXIT 244", [g(street="FLORIDAS TPKE")]),
        ("MN-15", [g(("SR", "15"))]),
        ("IL-38 E", [g(("SR", "38"))]),
        ("I-44 (EASTBOUND)", [g(("I", "44"))]),
        ("US-BUS 53", [g(("US", "53"))]),
        ("1-40 EXIT 77", [g(("I", "40"))]),
        ("", []),
    ],
)
def test_parse_address(address, groups):
    assert parse_address(address) == groups


@pytest.mark.parametrize(
    ("tag", "refs"),
    [
        ("US 79;TX 6", [RoadRef("US", "79"), RoadRef("SR", "6")]),
        ("I 20", [RoadRef("I", "20")]),
        ("FM 485", [RoadRef("FM", "485")]),
        ("CTH HH", [RoadRef("CR", "HH")]),
        ("M 59", [RoadRef("SR", "59")]),  # Michigan
        ("K-96", [RoadRef("SR", "96")]),  # Kansas
        ("US 36 Business", [RoadRef("US", "36")]),
        ("County Road 115", [RoadRef("CR", "115")]),
        ("Wis 35", [RoadRef("SR", "35")]),
        ("weird", []),
    ],
)
def test_osm_refs(tag, refs):
    assert osm_refs(tag) == refs


def test_lookup_keys():
    assert lookup_keys(RoadRef("US", "79")) == ["US:79"]
    assert ref_key(RoadRef("SR", "79")) not in lookup_keys(RoadRef("US", "79"))
    # A bare "HWY 69" is a US or state route, never an interstate or county road.
    assert lookup_keys(RoadRef("ANY", "69")) == ["US:69", "SR:69"]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("South Western Avenue", "S WESTERN AVE"),
        ("Cobblestone Drive", "COBBLESTONE DR"),
        ("Couchville Pike", "COUCHVILLE PIKE"),
        ("Florida's Turnpike", "FLORIDAS TPKE"),
        ("New Jersey Turnpike", "NEW JERSEY TPKE"),
    ],
)
def test_street_names_normalise_to_the_same_form(a, b):
    assert normalise_street(a) == normalise_street(b)


def test_co_prefix_depends_on_the_state():
    assert parse_address("CO-12", "CO") == [RoadGroup(refs=(RoadRef("SR", "12"),))]
    assert parse_address("CO-12", "WI") == [RoadGroup(refs=(RoadRef("CR", "12"),))]
    assert parse_address("CO-HH", "WI") == [RoadGroup(refs=(RoadRef("CR", "HH"),))]
    assert parse_address("CO-12") == [RoadGroup(refs=(RoadRef("CR", "12"),))]

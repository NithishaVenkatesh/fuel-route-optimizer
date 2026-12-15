import pytest

from routing.geo.pois import PoiIndex, name_tokens, store_number


def poi(lat, lon, **tags):
    return {"type": "node", "lat": lat, "lon": lon, "tags": {"amenity": "fuel", **tags}}


@pytest.fixture
def idx():
    return PoiIndex.from_overpass(
        [
            poi(44.019, -90.503, name="Kwik Trip", brand="Kwik Trip", ref="796"),
            poi(44.030, -90.520, name="Kwik Trip", brand="Kwik Trip", ref="801"),
            poi(
                35.10, -92.00, name="Pony Express Travel Plaza", phone="+1 501 555 0166"
            ),  # "6" in phone
            poi(35.50, -92.30, name="Pony Express #16"),  # 16 contains 6
            {
                "type": "way",
                "center": {"lat": 32.930, "lon": -112.673},
                "tags": {"brand": "Pilot", "name": "Pilot Travel Center"},
            },
            poi(36.0, -95.0, name="Love's", brand="Love's"),
            poi(36.01, -95.01, name="Casey's"),
            poi(40.0, -90.0, name="Shell"),
            poi(40.02, -90.02, name="Shell"),
        ]
    )


def test_name_tokens_drop_noise_and_apostrophes():
    assert name_tokens("LOVES TRAVEL STOPS #399") == {"LOVES"}
    assert name_tokens("Love's") == {"LOVES"}
    assert name_tokens("PILOT TRAVEL CENTER #1243") == {"PILOT"}


def test_store_number():
    assert store_number("KWIK TRIP #796") == "796"
    assert store_number("SPEEDWAY # 0042") == "42"
    assert store_number("WOODSHED OF BIG CABIN") is None


def test_store_number_match_is_exact_not_substring(idx):
    assert idx.by_store_number(44.0, -90.5, "KWIK TRIP #796") == (44.019, -90.503)
    # Pony Express #6: neither the phone number nor "#16" may match.
    assert idx.by_store_number(35.2, -92.1, "PONY EXPRESS TRAVEL PLAZA #6") is None


def test_store_number_needs_a_shared_name(idx):
    assert idx.by_store_number(44.0, -90.5, "SPEEDWAY #796") is None


def test_refine_snaps_exit_pin_to_same_brand_forecourt(idx):
    assert idx.refine(32.935, -112.680, "PILOT TRAVEL CENTER #1243") == (32.930, -112.673)
    assert idx.refine(32.935, -112.680, "FLYING J #1") is None  # no Flying J nearby


def test_refine_radius_is_one_mile(idx):
    assert idx.refine(33.0, -112.673, "PILOT #1243") is None  # ~4.8 mi away


def test_unique_name_only_when_unique(idx):
    assert idx.by_unique_name(36.0, -95.0, "LOVES TRAVEL STOPS #399") == (36.0, -95.0)
    assert idx.by_unique_name(40.0, -90.0, "SHELL") is None  # two Shells within 5 mi

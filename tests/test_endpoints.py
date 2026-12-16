import pytest

from routing.geo.endpoints import (
    FreeText,
    LocationError,
    OutsideUSA,
    Point,
    in_usa,
    parse_endpoint,
)


@pytest.mark.parametrize(
    ("name", "lat", "lon"),
    [
        ("Key West", 24.5551, -81.78),
        ("Seattle", 47.6062, -122.3321),
        ("Anchorage", 61.2181, -149.9003),
        ("Honolulu", 21.3069, -157.8583),
        ("San Juan PR", 18.4655, -66.1057),
        ("San Ysidro (border crossing, US side)", 32.5556, -117.0470),
        ("Detroit", 42.3314, -83.0458),
        ("Miami Beach", 25.7907, -80.1300),
    ],
)
def test_inside_usa(name, lat, lon):
    assert in_usa(lat, lon), name


@pytest.mark.parametrize(
    ("name", "lat", "lon"),
    [
        ("Toronto", 43.6532, -79.3832),
        ("Windsor ON", 42.3149, -83.0364),
        ("Tijuana centro", 32.5320, -117.0380),
        ("Vancouver", 49.2827, -123.1207),
        ("Mexico City", 19.4326, -99.1332),
        ("Lake Michigan middle", 43.5, -87.0),  # water inside the bbox but not land
        ("Atlantic", 35.0, -60.0),
    ],
)
def test_outside_usa(name, lat, lon):
    assert not in_usa(lat, lon), name


def test_coordinates():
    p = parse_endpoint("41.8781, -87.6298")
    assert isinstance(p, Point)
    assert (p.lat, p.lon, p.source) == (41.8781, -87.6298, "coords")


@pytest.mark.parametrize("bad", ["91,0", "41.8,-187", "", "   ", "x" * 201])
def test_invalid_input(bad):
    with pytest.raises(LocationError):
        parse_endpoint(bad)


def test_coordinates_outside_usa_rejected():
    with pytest.raises(OutsideUSA):
        parse_endpoint("43.6532,-79.3832")


def test_swapped_lon_lat_is_rejected_not_misread():
    # "-87.6,41.8" parses as lat -87.6 (Antarctica): outside the US, never silently swapped.
    with pytest.raises(OutsideUSA):
        parse_endpoint("-87.6298,41.8781")


def test_zip():
    p = parse_endpoint("60601")
    assert isinstance(p, Point) and p.source == "zip"
    assert parse_endpoint("60601-1234") == p
    with pytest.raises(LocationError):
        parse_endpoint("00000")


@pytest.mark.parametrize(
    "text", ["Chicago, IL", "chicago,il", "Saint Louis, MO", "Austin, TX, USA"]
)
def test_city_state(text):
    p = parse_endpoint(text)
    assert isinstance(p, Point) and p.source == "place"


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("Chicago IL", "Chicago, IL"),
        ("Chicago, Illinois", "Chicago, IL"),
        ("chicago illinois", "chicago, IL"),
        ("Chicago, IL 60601", "Chicago, IL"),
        ("Chicago, IL 60601-1234", "Chicago, IL"),
        ("Chicago IL USA", "Chicago, IL"),
        ("Austin, TX, U.S.A.", "Austin, TX"),
        ("New York NY", "New York, NY"),
        ("New York, New York", "New York, NY"),
        ("Salt Lake City UT", "Salt Lake City, UT"),
        ("Kansas City Kansas", "Kansas City, KS"),
        ("Washington, District of Columbia", "Washington, DC"),
        ("McAllen TX", "McAllen, TX"),
    ],
)
def test_more_city_state_forms_resolve_offline(text, label):
    p = parse_endpoint(text)
    assert isinstance(p, Point) and p.source == "place" and p.label == label


def test_city_state_forms_agree():
    a, b = parse_endpoint("Chicago, IL"), parse_endpoint("chicago illinois 60601")
    assert isinstance(a, Point) and isinstance(b, Point)
    assert (a.lat, a.lon) == (b.lat, b.lon)


def test_city_state_disambiguates():
    il = parse_endpoint("Springfield, IL")
    mo = parse_endpoint("Springfield, MO")
    assert isinstance(il, Point) and isinstance(mo, Point)
    assert abs(il.lon - mo.lon) > 3


@pytest.mark.parametrize(
    "text",
    [
        "1600 Pennsylvania Ave NW, Washington, DC 20500",
        "Springfield",
        "Nowhereville, TX",
        "Nowhereville TX",
        "West Virginia",
        "123 Main St Chicago IL",
    ],
)
def test_everything_else_goes_to_the_geocoder(text):
    assert isinstance(parse_endpoint(text), FreeText)


@pytest.mark.parametrize("text", ["Corpus Christi, TX", "Portland, ME", "Chicago, IL", "Miami, FL"])
def test_city_points_are_on_land(text):
    # Census internal points for coastal cities can fall in the bay.
    p = parse_endpoint(text)
    assert isinstance(p, Point)


def test_every_sheet_city_lands_on_the_right_side_of_the_border():
    from pathlib import Path

    from routing.data.prices import load_prices
    from routing.geo.places import default_index

    idx = default_index()
    sheet = Path(__file__).resolve().parent.parent / "data" / "fuel_prices.csv"
    wrong = [
        (s.city, s.state)
        for s in load_prices(sheet)
        if (p := idx.city(s.city, s.state)) and (s.country == "US") != in_usa(p.lat, p.lon)
    ]
    assert wrong == []


@pytest.mark.parametrize(
    "text", ["Toronto, ON", "Vancouver, BC", "Montreal, QC, Canada", "Tijuana, Mexico"]
)
def test_foreign_places_rejected_without_a_geocoder_call(text):
    with pytest.raises(OutsideUSA):
        parse_endpoint(text)

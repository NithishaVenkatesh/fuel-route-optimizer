import pytest

from routing.geo.names import compact, normalise_place, strip_census_suffix
from routing.geo.places import default_index


@pytest.fixture(scope="module")
def idx():
    return default_index()


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Saint Johns", "ST JOHNS"),
        ("St. Johns", "ST JOHNS"),
        ("Mc Calla", "MCCALLA"),
        ("Fort Worth", "FT WORTH"),
        ("Mount Vernon", "MT VERNON"),
        ("Sault Sainte Marie", "SAULT STE MARIE"),
        ("  Gansevoort      ", "GANSEVOORT"),
        ("Winston-Salem", "WINSTON SALEM"),
    ],
)
def test_normalise_place(raw, expected):
    assert normalise_place(raw) == expected


def test_census_suffix_and_compact_key():
    assert strip_census_suffix("Abbeville city") == "ABBEVILLE"
    assert strip_census_suffix("Nashville-Davidson metropolitan government (balance)") == (
        "NASHVILLE-DAVIDSON"
    )
    assert compact("DE FOREST") == compact("DEFOREST")


def test_city_lookup_is_state_scoped(idx):
    il, ma = idx.city("Springfield", "IL"), idx.city("Springfield", "MA")
    assert il and ma
    assert il.lat == pytest.approx(39.8, abs=0.2)
    assert ma.lat == pytest.approx(42.1, abs=0.2)


@pytest.mark.parametrize(
    ("city", "state"),
    [
        ("Gansevoort", "NY"),  # hamlet: only in GeoNames
        ("Saint Johns", "FL"),
        ("Mc Calla", "AL"),
        ("De Forest", "WI"),
        ("Sudbury", "ON"),
    ],
)
def test_sheet_spellings_resolve(idx, city, state):
    assert idx.city(city, state) is not None


def test_unknown_city_is_none(idx):
    assert idx.city("Nowhereville Zzz", "TX") is None
    assert idx.city("Chicago", "ZZ") is None


def test_zip_lookup(idx):
    p = idx.zip("60601")
    assert p and p.lat == pytest.approx(41.886, abs=0.05)
    assert idx.zip("60601-1234") == p
    assert idx.zip("6060") is None
    assert idx.zip("abcde") is None


def test_sheet_city_coverage(idx):
    from pathlib import Path

    from routing.data.prices import load_prices

    stations = load_prices(Path(__file__).resolve().parent.parent / "data" / "fuel_prices.csv")
    missing = [s for s in stations if idx.city(s.city, s.state) is None]
    assert len(missing) / len(stations) < 0.005  # measured 0.4% during research


def test_coastal_city_point_is_downtown_not_in_the_bay(idx):
    # The Census internal point for Corpus Christi is out in the bay (-97.17).
    p = idx.city("Corpus Christi", "TX")
    assert p.lon == pytest.approx(-97.40, abs=0.05)


@pytest.mark.parametrize(
    ("city", "state", "lat", "lon"),
    [
        ("Geneva", "OH", 41.80, -80.95),  # not the hamlet near Lancaster
        ("Cottondale", "AL", 33.19, -87.46),  # not the one near Dothan
        ("Corpus Christi", "TX", 27.80, -97.40),
        ("Anchorage", "AK", 61.218, -149.90),  # downtown, not the municipality's centroid
    ],
)
def test_homonyms_resolve_to_the_real_town(idx, city, state, lat, lon):
    p = idx.city(city, state)
    assert (p.lat, p.lon) == pytest.approx((lat, lon), abs=0.1)

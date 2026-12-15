from pathlib import Path

import pytest

from routing.data.prices import PriceDataError, load_prices, parse_rows

REPO_CSV = Path(__file__).resolve().parent.parent / "data" / "fuel_prices.csv"


def row(
    opis="1",
    name="PILOT #1",
    addr="I-8, EXIT 119",
    city="Gila Bend",
    state="AZ",
    rack="930",
    price="3.899",
):
    return {
        "OPIS Truckstop ID": opis,
        "Truckstop Name": name,
        "Address": addr,
        "City": city,
        "State": state,
        "Rack ID": rack,
        "Retail Price": price,
    }


def test_exact_duplicate_rows_collapse_to_one_quote():
    (s,) = parse_rows([row(), row()])
    assert s.n_quotes == 1


def test_same_price_under_name_variant_is_one_quote():
    (s,) = parse_rows([row(name="PILOT TRAVEL CENTER #1243"), row(name="PILOT #1243")])
    assert s.n_quotes == 1
    assert s.name == "PILOT TRAVEL CENTER #1243"


def test_conflicting_prices_use_median_by_default():
    (s,) = parse_rows([row(price="3.0"), row(price="3.2"), row(price="4.0")])
    assert s.price == pytest.approx(3.2)
    assert (s.price_min, s.price_max, s.n_quotes) == (3.0, 4.0, 3)


@pytest.mark.parametrize(("agg", "expected"), [("min", 3.0), ("max", 4.0), ("median", 3.5)])
def test_aggregation_setting(agg, expected):
    (s,) = parse_rows([row(price="3.0"), row(price="4.0")], agg)
    assert s.price == pytest.approx(expected)


def test_unknown_aggregation_rejected():
    with pytest.raises(ValueError):
        parse_rows([row()], "mean")  # type: ignore[arg-type]


def test_whitespace_is_normalised():
    (s,) = parse_rows([row(city="Gansevoort                    ", name="  WILTON   PLAZA ")])
    assert s.city == "Gansevoort"
    assert s.name == "WILTON PLAZA"


def test_canadian_province_flagged():
    us, ca = parse_rows([row(opis="1"), row(opis="2", state="ON")])
    assert (us.country, ca.country) == ("US", "CA")


@pytest.mark.parametrize("price", ["0", "-3", "45.0", "abc", ""])
def test_bad_prices_dropped(price):
    assert parse_rows([row(price=price)]) == []


def test_missing_column_is_an_error():
    bad = row()
    del bad["Retail Price"]
    with pytest.raises(PriceDataError):
        parse_rows([bad])


def test_parsing_is_deterministic_and_idempotent():
    rows = [row(opis="2"), row(opis="1"), row(opis="2", price="3.5")]
    assert parse_rows(rows) == parse_rows(list(reversed(rows)))
    first = parse_rows(rows)
    assert first == parse_rows(rows)
    assert [s.opis_id for s in first] == [1, 2]


def test_real_sheet_profile():
    stations = load_prices(REPO_CSV)
    assert len(stations) == 6738
    assert sum(s.n_quotes > 1 for s in stations) == 597
    assert all(1.0 <= s.price <= 10.0 for s in stations)
    assert {s.country for s in stations} == {"US", "CA"}

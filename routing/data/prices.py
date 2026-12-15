"""Load and clean the OPIS fuel price sheet.

The sheet lists some stations several times (same OPIS id, address and rack): some
with different prices, some with the same price under a name variant, and a few
byte-identical rows. We collapse each id to one record
and keep the spread so callers can see what was aggregated.
"""

from __future__ import annotations

import csv
import statistics
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

Aggregation = Literal["median", "min", "max"]

CANADIAN_PROVINCES = frozenset(
    {"AB", "BC", "MB", "NB", "NL", "NS", "NT", "NU", "ON", "PE", "QC", "SK", "YT"}
)
MIN_PRICE = 1.0
MAX_PRICE = 10.0


@dataclass(frozen=True, slots=True)
class StationPrice:
    opis_id: int
    name: str
    address: str
    city: str
    state: str
    country: str
    rack_id: int
    price: float
    price_min: float
    price_max: float
    n_quotes: int


class PriceDataError(ValueError):
    """Raised when the sheet is structurally unusable."""


_AGGREGATORS: dict[str, Callable[[list[float]], float]] = {
    "median": statistics.median,
    "min": min,
    "max": max,
}

REQUIRED_COLUMNS = (
    "OPIS Truckstop ID",
    "Truckstop Name",
    "Address",
    "City",
    "State",
    "Rack ID",
    "Retail Price",
)


def _clean(value: str) -> str:
    return " ".join(value.split())


def parse_rows(
    rows: Iterable[dict[str, str]], aggregation: Aggregation = "median"
) -> list[StationPrice]:
    if aggregation not in _AGGREGATORS:
        raise ValueError(f"unknown aggregation {aggregation!r}")
    agg = _AGGREGATORS[aggregation]

    seen_rows: set[tuple[str, ...]] = set()
    first: dict[int, dict[str, str]] = {}
    quotes: dict[int, list[float]] = {}

    for raw in rows:
        missing = [c for c in REQUIRED_COLUMNS if c not in raw]
        if missing:
            raise PriceDataError(f"missing columns: {', '.join(missing)}")
        row = {k: _clean(raw[k]) for k in REQUIRED_COLUMNS}
        try:
            opis_id = int(row["OPIS Truckstop ID"])
            price = float(row["Retail Price"])
        except ValueError:
            continue
        if not MIN_PRICE <= price <= MAX_PRICE:
            continue
        # A quote is (station, price). The same quote under a name variant
        # ("PILOT #1243" / "PILOT TRAVEL CENTER #1243") is not a second quote.
        key = (str(opis_id), repr(price))
        if key in seen_rows:
            continue
        seen_rows.add(key)

        first.setdefault(opis_id, row)
        quotes.setdefault(opis_id, []).append(price)

    stations = []
    for opis_id, row in first.items():
        prices = quotes[opis_id]
        state = row["State"].upper()
        stations.append(
            StationPrice(
                opis_id=opis_id,
                name=row["Truckstop Name"],
                address=row["Address"],
                city=row["City"],
                state=state,
                country="CA" if state in CANADIAN_PROVINCES else "US",
                rack_id=int(row["Rack ID"]) if row["Rack ID"].isdigit() else 0,
                price=round(float(agg(prices)), 6),
                price_min=min(prices),
                price_max=max(prices),
                n_quotes=len(prices),
            )
        )
    stations.sort(key=lambda s: s.opis_id)
    return stations


def load_prices(path: Path, aggregation: Aggregation = "median") -> list[StationPrice]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return parse_rows(csv.DictReader(fh), aggregation)

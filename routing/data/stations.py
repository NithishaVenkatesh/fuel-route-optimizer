"""Station table used at request time: prices plus where each station is.

data/stations.csv is produced offline by `manage.py build_stations` and committed,
so the service never needs OSM or a geocoder at runtime. Loaded once per process
into numpy arrays (6.7k rows, well under a megabyte).
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import numpy.typing as npt

from routing.geo.corridor import StationPoints, haversine_mi

DATA_DIR = Path(__file__).resolve().parent.parent.parent / "data"
COLUMNS = (
    "opis_id", "name", "address", "city", "state", "country", "price", "price_min",
    "price_max", "n_quotes", "lat", "lon", "method", "uncertainty_mi",
)  # fmt: skip


@dataclass(frozen=True)
class StationStore:
    opis_id: npt.NDArray[np.int64]
    name: list[str]
    address: list[str]
    city: list[str]
    state: list[str]
    country: list[str]
    price: npt.NDArray[np.float64]
    price_min: npt.NDArray[np.float64]
    price_max: npt.NDArray[np.float64]
    n_quotes: npt.NDArray[np.int64]
    lat: npt.NDArray[np.float64]
    lon: npt.NDArray[np.float64]
    method: list[str]
    uncertainty_mi: npt.NDArray[np.float64]

    @classmethod
    def from_csv(cls, path: Path) -> StationStore:
        with path.open(newline="", encoding="utf-8") as fh:
            rows = [r for r in csv.DictReader(fh) if r["lat"] and r["lon"]]

        def f(col: str) -> npt.NDArray[np.float64]:
            return np.array([float(r[col]) for r in rows], dtype=np.float64)

        def i(col: str) -> npt.NDArray[np.int64]:
            return np.array([int(r[col]) for r in rows], dtype=np.int64)

        def s(col: str) -> list[str]:
            return [r[col] for r in rows]

        return cls(
            opis_id=i("opis_id"), name=s("name"), address=s("address"), city=s("city"),
            state=s("state"), country=s("country"), price=f("price"), price_min=f("price_min"),
            price_max=f("price_max"), n_quotes=i("n_quotes"), lat=f("lat"), lon=f("lon"),
            method=s("method"), uncertainty_mi=f("uncertainty_mi"),
        )  # fmt: skip

    def __len__(self) -> int:
        return len(self.opis_id)

    @property
    def points(self) -> StationPoints:
        pts: StationPoints | None = self.__dict__.get("_points")
        if pts is None:
            pts = StationPoints(self.lat, self.lon, self.uncertainty_mi)
            object.__setattr__(self, "_points", pts)
        return pts

    def reference_price(self, lat: float, lon: float, radius_mi: float = 25.0) -> float:
        """Price used to value fuel already in the tank at the start.

        The cheapest station within radius_mi of the origin (what a driver filling
        up before leaving would plausibly have paid); otherwise the median price.
        """
        if len(self) == 0:
            raise ValueError("no stations loaded")
        d = haversine_mi(np.full(len(self), lat), np.full(len(self), lon), self.lat, self.lon)
        near = self.price[d <= radius_mi]
        return float(near.min()) if len(near) else float(np.median(self.price))


@cache
def default_store() -> StationStore:
    return StationStore.from_csv(DATA_DIR / "stations.csv")

"""Nearest known on-road point (fuel stations, exits) to an arbitrary coordinate.

ORS only snaps an input point to a road within 350 m. A city centroid or a typed
coordinate can be further than that from any road (a park, a lake shore). Fuel
stations and motorway exits are on roads by definition, so the nearest one is a
safe substitute for one retry.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from routing.geo.corridor import haversine_mi


@dataclass(frozen=True)
class SnapIndex:
    lat: npt.NDArray[np.float64]
    lon: npt.NDArray[np.float64]

    def nearest(self, lat: float, lon: float, max_mi: float = 15.0) -> tuple[float, float] | None:
        if len(self.lat) == 0:
            return None
        d = haversine_mi(
            np.full(len(self.lat), lat), np.full(len(self.lon), lon), self.lat, self.lon
        )
        i = int(np.argmin(d))
        return (float(self.lat[i]), float(self.lon[i])) if d[i] <= max_mi else None

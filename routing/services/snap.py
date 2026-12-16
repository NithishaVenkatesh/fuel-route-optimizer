"""Nearest known on-road point (fuel stations, exits) to an arbitrary coordinate.

ORS only snaps an input point to a road within 350 m. A city centroid or a typed
coordinate can be further than that from any road (a park, a lake shore). Fuel
stations and motorway exits are on roads by definition, so the nearest one is a
safe substitute for one retry.

Only stations whose position is known to be on a road may be used: a station placed
at its town's centre is exactly the kind of point that just failed (Casper, WY: the
"nearest station" was the town-centre point itself, and the retry failed the same
way). Points inside the provider's 350 m snapping radius are skipped for the same
reason.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from routing.geo.corridor import haversine_mi

PROVIDER_SNAP_RADIUS_MI = 350 / 1609.344
MAX_UNCERTAINTY_MI = 0.5  # exit, exit_poi, poi_store, override: on the road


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
        d = np.where(d < PROVIDER_SNAP_RADIUS_MI, np.inf, d)
        i = int(np.argmin(d))
        return (float(self.lat[i]), float(self.lon[i])) if d[i] <= max_mi else None

    @classmethod
    def on_road(
        cls,
        lat: npt.NDArray[np.float64],
        lon: npt.NDArray[np.float64],
        uncertainty_mi: npt.NDArray[np.float64],
    ) -> SnapIndex:
        """Keep only points placed precisely enough to be on a road."""
        keep = uncertainty_mi <= MAX_UNCERTAINTY_MI
        return cls(lat[keep], lon[keep])

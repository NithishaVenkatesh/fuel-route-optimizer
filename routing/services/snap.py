"""Nearest known on-road point (fuel stations, exits) to an arbitrary coordinate.

ORS only snaps an input point to a road within 350 m. A city centroid or a typed
coordinate can be further than that from any road (a park, a lake shore). Fuel
stations and motorway exits are on roads by definition, so the nearest one is a
safe substitute for one retry.

Only points known to be on or beside a road may be used: a station placed at its
town's centre is exactly the kind of point that just failed (Casper, WY: the
"nearest station" was the town-centre point itself, and the retry failed the same
way). Points inside the provider's 350 m snapping radius are skipped for the same
reason.

Whether a point is on a road depends on how it was placed, not on how uncertain the
station's position is: an exit junction or a road crossing is on the road even when
the station could be a few miles from it.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from routing.geo.corridor import haversine_mi

PROVIDER_SNAP_RADIUS_MI = 350 / 1609.344
# Placement methods whose point is a junction, a crossing or a forecourt.
ON_ROAD_METHODS = frozenset(
    {"exit", "mile_marker", "exit_poi", "chain_store", "poi_store", "chain_unique",
     "crossing_poi", "road_poi", "poi_name", "crossing"}
)  # fmt: skip
MAX_OVERRIDE_UNCERTAINTY_MI = 0.5  # a manual override is a forecourt only if precise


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
        method: list[str],
        uncertainty_mi: npt.NDArray[np.float64],
    ) -> SnapIndex:
        """Keep only points that sit on or beside a road."""
        m = np.array(method)
        keep = np.isin(m, list(ON_ROAD_METHODS)) | (
            (m == "override") & (uncertainty_mi <= MAX_OVERRIDE_UNCERTAINTY_MI)
        )
        return cls(lat[keep], lon[keep])

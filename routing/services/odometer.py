"""Route miles and driven miles: the same trip less its ferry crossings.

A ferry carries the car without burning its fuel, so the optimiser plans on driven
miles: a station 30 miles past a 16-mile ferry is 14 driven miles from the
terminal, not 30. Positions shown to the user stay in route miles.

Example (Cape May to Lewes): route 24.3 mi, of which mile 2.1 to 18.3 is the ferry.
    driven(1.0) = 1.0, driven(10.0) = 2.1, driven(24.3) = 8.1
    real(2.1) = 2.1 (the ferry terminal), real(5.0) = 21.2
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from routing.upstream.ors import Route

from .routes import route_miles


@dataclass(frozen=True)
class Odometer:
    ferries: tuple[tuple[float, float], ...] = ()  # (from, to) route miles, sorted

    @classmethod
    def of(cls, route: Route) -> Odometer:
        if not route.ferries:
            return cls()
        cum = route_miles(route)
        return cls(tuple(sorted((float(cum[a]), float(cum[b])) for a, b in route.ferries)))

    def driven(self, route_mi: float | npt.ArrayLike) -> npt.NDArray[np.float64]:
        """Driven miles at a route mile (ferry miles excluded)."""
        p = np.asarray(route_mi, dtype=np.float64)
        out = p.copy()
        for a, b in self.ferries:
            out -= np.clip(p - a, 0.0, b - a)
        return out

    def real(self, driven_mi: float) -> float:
        """The route mile at a driven mile; a ferry terminal maps to the boarding side."""
        p = driven_mi
        for a, b in self.ferries:
            if p > a:
                p += b - a
        return p

    def on_ferry(self, route_mi: Sequence[float] | npt.ArrayLike) -> npt.NDArray[np.bool_]:
        """True strictly inside a crossing: nowhere to stop for fuel."""
        p = np.asarray(route_mi, dtype=np.float64)
        out = np.zeros(p.shape, dtype=bool)
        for a, b in self.ferries:
            out |= (p > a) & (p < b)
        return out

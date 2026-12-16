"""Extra miles driven to leave the route, reach a station and get back on.

Calibrated, not assumed. 1,747 real detours were measured with the routing
provider's matrix service: for an OpenStreetMap fuel station S at route mile p on
31 US routes (interstates, US highways, rural state roads, cities),

    real detour = road(A -> S) + road(S -> B) - road(A -> B)

with A and B on the route either side of p. Real detour against straight-line
off-route distance d:

    d (mi)        n    median detour   median detour / 2d
    < 0.1        204       0.26             1.82
    0.1 - 0.25   215       0.61             1.81
    0.25 - 0.5   204       1.03             1.48
    0.5 - 1      196       1.63             1.18
    1 - 5        522       3.1 - 8.5        ~1.05
    5 - 15       402      11 - 19           ~0.9

Short detours are the *most* circuitous: even a station beside the interstate
costs an off-ramp, a turn and an on-ramp. That matches the literature (Giacomin &
Levinson 2015, "short trips are more circuitous"; Boscoe et al. 2012). Long ones
fall below 2d because you rarely come back the way you went: you leave at one
point and rejoin further on.

A single factor can't follow that curve, so this is a monotone piecewise-linear
fit through the knots below (robust soft-L1 loss). Five-fold cross-validation,
holding out whole routes:

    model                      MAE (d <= 3 mi)   MAE (all)   P90 error (all)
    2d x 1.3 (previous)            1.14 mi         2.86 mi       8.8 mi
    2d x 1.1 / 1.25 / 1.4 bands    1.12            3.24         10.4
    this curve                     1.05            1.93          5.0

Even so, two stations the same distance off the road can differ by 4x (the
interquartile ratio at d < 0.1 mi is 1.0 - 4.4): distance alone can't predict
the access road. detour_mode="road" measures it instead.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

KNOTS_MI = np.array([0.0, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 8.0, 15.0])
TOTAL_DETOUR_MI = np.array([0.04, 0.603, 0.876, 1.448, 2.11, 4.217, 6.698, 10.027, 14.248, 26.768])
_TAIL_SLOPE = float((TOTAL_DETOUR_MI[-1] - TOTAL_DETOUR_MI[-2]) / (KNOTS_MI[-1] - KNOTS_MI[-2]))


def estimate_detour_mi(offroute_mi: float | npt.ArrayLike) -> npt.NDArray[np.float64]:
    """Total extra miles (out and back) for a station offroute_mi off the route."""
    d = np.maximum(np.asarray(offroute_mi, dtype=np.float64), 0.0)
    inside = np.interp(d, KNOTS_MI, TOTAL_DETOUR_MI)
    beyond = TOTAL_DETOUR_MI[-1] + (d - KNOTS_MI[-1]) * _TAIL_SLOPE
    out: npt.NDArray[np.float64] = np.where(d > KNOTS_MI[-1], beyond, inside)
    return out

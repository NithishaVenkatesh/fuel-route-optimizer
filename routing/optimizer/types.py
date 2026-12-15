from __future__ import annotations

from dataclasses import dataclass, field

EPS = 1e-9


@dataclass(frozen=True, slots=True)
class Candidate:
    """A station that can be used on this route.

    position_mi: distance along the route to the point closest to the station.
    detour_mi:   one-way distance from the route to the station (0 = on the route).
    """

    key: int
    position_mi: float
    price: float
    detour_mi: float = 0.0


def visit_order(c: Candidate) -> tuple[float, float, int]:
    """Stations are visited by position; at the same position, pricier first.

    The model visits stations in route order. Only exact ties need a rule, and with
    real projected positions (floats) they essentially never happen. Pricier-first
    allows the canonical "buy just enough to reach the cheaper one" move. (The other
    order can win in contrived cases: fill at a cheap off-road pump, then top up at an
    on-road one at the same spot.) All solvers and the test oracle share this rule.
    """
    return (c.position_mi, -c.price, c.key)


@dataclass(frozen=True, slots=True)
class Purchase:
    candidate: Candidate
    miles: float  # fuel bought, expressed in miles of range

    def gallons(self, mpg: float) -> float:
        return self.miles / mpg

    def cost(self, mpg: float) -> float:
        return self.gallons(mpg) * self.candidate.price


@dataclass(frozen=True, slots=True)
class Plan:
    purchases: list[Purchase] = field(default_factory=list)
    route_mi: float = 0.0
    start_fuel_mi: float = 0.0

    def purchased_miles(self) -> float:
        return sum(p.miles for p in self.purchases)

    def cost(self, mpg: float) -> float:
        return sum(p.cost(mpg) for p in self.purchases)


class Infeasible(Exception):
    """No plan exists: some stretch is longer than one tank."""

    def __init__(self, gap_start_mi: float, gap_end_mi: float) -> None:
        super().__init__(f"no fuel available between mile {gap_start_mi:.1f} and {gap_end_mi:.1f}")
        self.gap_start_mi = gap_start_mi
        self.gap_end_mi = gap_end_mi


class TooFewStops(Exception):
    """The trip is possible, just not within the requested number of stops."""

    def __init__(self, max_stops: int, needed: int) -> None:
        super().__init__(
            f"no plan with at most {max_stops} stop(s); this trip needs at least {needed}"
        )
        self.max_stops = max_stops
        self.needed = needed

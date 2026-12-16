"""Exact fixed-path refuelling plan for stations on the route.

Khuller, Malekian & Mestre, "To Fill or Not to Fill: The Gas Station Problem"
(ACM TALG 2011), section 2.4. At each stop:

* if a strictly cheaper station (or the destination) is within one tank, buy just
  enough to reach the first such station;
* otherwise fill the tank and drive to the cheapest station within one tank,
  breaking ties toward the destination.

Start fuel uses the paper's reduction: a free virtual station placed
(capacity - start fuel) miles before the origin.

Detours are ignored here (all stations are treated as on the route). Production
always runs routing/optimizer/dp.py, which handles detours; this independent
implementation of the paper's greedy is kept as a test reference that the DP must
agree with whenever every station is on the route.
Complexity: O(n log n) (sparse-table range minimum); n is a few hundred.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from routing.optimizer.types import EPS, Candidate, Infeasible, Plan, Purchase, visit_order


class _RangeMin:
    """Index of the minimum price in [lo, hi], ties broken toward the larger index."""

    def __init__(self, prices: Sequence[float]) -> None:
        n = len(prices)
        self._p = prices
        self._t = [list(range(n))]
        j = 1
        while (1 << j) <= n:
            prev, half = self._t[-1], 1 << (j - 1)
            self._t.append([self._better(prev[i], prev[i + half]) for i in range(n - (1 << j) + 1)])
            j += 1

    def _better(self, a: int, b: int) -> int:
        return b if self._p[b] <= self._p[a] else a

    def query(self, lo: int, hi: int) -> int:
        k = (hi - lo + 1).bit_length() - 1
        return self._better(self._t[k][lo], self._t[k][hi - (1 << k) + 1])


def plan_on_route(
    candidates: Sequence[Candidate],
    route_mi: float,
    capacity_mi: float,
    start_fuel_mi: float,
) -> Plan:
    if not 0 <= start_fuel_mi <= capacity_mi + EPS:
        raise ValueError("start fuel must be between 0 and capacity")
    if route_mi < 0 or capacity_mi <= 0:
        raise ValueError("route and capacity must be positive")

    real = sorted(
        (c for c in candidates if -EPS <= c.position_mi <= route_mi + EPS),
        key=visit_order,
    )
    # Node 0: free virtual station; nodes 1..n: stations; node n+1: destination.
    pos = [start_fuel_mi - capacity_mi] + [c.position_mi for c in real] + [route_mi]
    price = [0.0] + [c.price for c in real] + [-math.inf]
    n = len(pos)

    # First strictly cheaper node ahead (monotonic stack).
    next_cheaper = [n] * n
    stack: list[int] = []
    for i in range(n):
        while stack and price[i] < price[stack[-1]]:
            next_cheaper[stack.pop()] = i
        stack.append(i)

    rmq = _RangeMin(price)
    purchases: list[Purchase] = []
    i, fuel = 0, 0.0
    while i != n - 1:
        # Furthest node reachable on a full tank from i.
        reach = i
        while reach + 1 < n and pos[reach + 1] - pos[i] <= capacity_mi + EPS:
            reach += 1
        if reach == i:
            raise Infeasible(max(pos[i], 0.0), pos[i + 1])

        j = next_cheaper[i]
        if j <= reach:
            need = pos[j] - pos[i] - fuel
            if need > EPS:
                _buy(purchases, i, real, need)
                fuel += need
        else:
            j = rmq.query(i + 1, reach)
            _buy(purchases, i, real, capacity_mi - fuel)
            fuel = capacity_mi
        fuel -= pos[j] - pos[i]
        i = j

    return Plan(purchases=purchases, route_mi=route_mi, start_fuel_mi=start_fuel_mi)


def _buy(purchases: list[Purchase], node: int, real: Sequence[Candidate], miles: float) -> None:
    if node == 0 or miles <= EPS:  # the virtual station's fuel is the start fuel
        return
    purchases.append(Purchase(candidate=real[node - 1], miles=miles))

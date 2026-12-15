"""Brute-force reference: DP over (node, integer fuel, stops used) for integer instances.

With integer positions, detours and capacity, an optimal plan buys integer amounts
(each purchase ends exactly where some later leg needs it), so this is exact.
O(n * U^2 * stops): only for tiny test instances.

Visiting a station with detour d means driving d in and d back out; passing it
costs nothing. Stations are visited in route order with the same tie rule as the
solvers (types.visit_order), so this checks the solvers within the same model.
"""

from __future__ import annotations

import math

from routing.optimizer.types import Candidate, visit_order


def brute_force_cost(
    cands: list[Candidate],
    route: int,
    capacity: int,
    start: int,
    max_stops: int | None = None,
    stop_penalty: float = 0.0,
) -> float:
    nodes = sorted((c for c in cands if 0 <= c.position_mi <= route), key=visit_order)
    pos = [0, *(int(c.position_mi) for c in nodes), route]
    cap_stops = len(nodes) if max_stops is None else max_stops
    inf = math.inf
    # best[k][s][f]: cheapest spend on the route at node k, s stops used, f miles of fuel.
    best = [[[inf] * (capacity + 1) for _ in range(cap_stops + 1)] for _ in pos]
    best[0][0][start] = 0.0
    for k in range(len(pos) - 1):
        gap = pos[k + 1] - pos[k]
        for s in range(cap_stops + 1):
            for f in range(capacity + 1):
                here = best[k][s][f]
                if here == inf:
                    continue
                outcomes = [(f, s, here)]  # drive past
                if k > 0 and s < cap_stops:
                    station = nodes[k - 1]
                    d = int(station.detour_mi)
                    if f >= d:  # reach the pump, buy, return to the route
                        for after_pump in range(max(f - d, d), capacity + 1):
                            spend = (after_pump - (f - d)) * station.price + stop_penalty
                            outcomes.append((after_pump - d, s + 1, here + spend))
                for fuel, used, spend in outcomes:
                    if fuel >= gap and spend < best[k + 1][used][fuel - gap]:
                        best[k + 1][used][fuel - gap] = spend
    return min(min(row) for row in best[-1])

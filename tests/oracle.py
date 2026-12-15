"""Brute-force reference: DP over (node, integer fuel) for integer instances.

With integer positions, detours and capacity, an optimal plan buys integer amounts
(each purchase ends exactly where some later leg needs it), so this is exact.
O(n * U^2): only for tiny test instances.

Visiting a station with detour d means driving d in and d back out; passing it
costs nothing.
"""

from __future__ import annotations

import math

from routing.optimizer.types import Candidate


def brute_force_cost(cands: list[Candidate], route: int, capacity: int, start: int) -> float:
    nodes = sorted((c for c in cands if 0 <= c.position_mi <= route), key=lambda c: c.position_mi)
    pos = [0, *(int(c.position_mi) for c in nodes), route]
    inf = math.inf
    # best[k][f]: cheapest spend standing on the route at node k with f miles of fuel.
    best = [[inf] * (capacity + 1) for _ in pos]
    best[0][start] = 0.0
    for k in range(len(pos) - 1):
        gap = pos[k + 1] - pos[k]
        for f in range(capacity + 1):
            here = best[k][f]
            if here == inf:
                continue
            outcomes = [(f, here)]  # drive past
            if k > 0:
                station = nodes[k - 1]
                d = int(station.detour_mi)
                if f >= d:  # reach the pump, buy b, return to the route
                    for after_pump in range(f - d, capacity + 1):
                        if after_pump < d:
                            continue
                        spend = (after_pump - (f - d)) * station.price
                        outcomes.append((after_pump - d, here + spend))
            for fuel, spend in outcomes:
                if fuel >= gap and spend < best[k + 1][fuel - gap]:
                    best[k + 1][fuel - gap] = spend
    return min(best[-1])

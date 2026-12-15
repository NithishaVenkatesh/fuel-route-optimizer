"""Exact refuelling plan when stations sit off the route.

Using a station d miles off the route costs a 2d round trip, and only if you stop
there. The distance between consecutive stops i -> j is therefore
    dist(i, j) = (pos_j - pos_i) + d_i + d_j
which is no longer a simple line, so the section 2.4 greedy does not apply.

Khuller, Malekian & Mestre (TALG 2011) section 2.1 solves the general case. Lemma 2.1:
for a fixed sequence of stops, fill up at u if the next stop is pricier, otherwise
buy just enough to reach it. So you arrive at a stop either empty, or with
U - dist(w, u) left after filling up at some cheaper w. That gives a finite state
space: (stop, where the last fill-up happened). We run the DP over it, optionally
with a cap on the number of stops (the paper's Delta).

Start fuel: a free virtual station placed (U - start) before the origin.
"""

from __future__ import annotations

import bisect
import math
from collections.abc import Sequence
from dataclasses import dataclass

from .types import EPS, Candidate, Infeasible, Plan, Purchase, visit_order

EMPTY = -1  # "arrived with an empty tank"


@dataclass(frozen=True, slots=True)
class _Node:
    pos: float
    detour: float
    price: float
    candidate: Candidate | None


def plan_with_detours(
    candidates: Sequence[Candidate],
    route_mi: float,
    capacity_mi: float,
    start_fuel_mi: float,
    max_stops: int | None = None,
    stop_penalty: float = 0.0,
) -> Plan:
    """stop_penalty is in the same units as price x miles (i.e. dollars x mpg). It
    is charged once per real stop inside the optimisation only; Plan.cost() still
    reports the fuel actually bought."""
    if not 0 <= start_fuel_mi <= capacity_mi + EPS:
        raise ValueError("start fuel must be between 0 and capacity")
    if max_stops is not None and max_stops < 0:
        raise ValueError("max_stops must be >= 0")
    if stop_penalty < 0:
        raise ValueError("stop_penalty must be >= 0")
    usable = sorted(
        (
            c
            for c in candidates
            if -EPS <= c.position_mi <= route_mi + EPS and 2 * c.detour_mi < capacity_mi
        ),
        key=visit_order,
    )
    nodes = (
        [_Node(start_fuel_mi - capacity_mi, 0.0, 0.0, None)]
        + [_Node(c.position_mi, c.detour_mi, c.price, c) for c in usable]
        + [_Node(route_mi, 0.0, -math.inf, None)]
    )
    n = len(nodes)
    t = n - 1
    U = capacity_mi

    def dist(i: int, j: int) -> float:
        return nodes[j].pos - nodes[i].pos + nodes[i].detour + nodes[j].detour

    # Successors within one tank, and for each node the cheaper predecessors it can be
    # reached from on a full tank (these define the "arrived with fuel" states).
    succ: list[list[int]] = [[] for _ in range(n)]
    for i in range(n - 1):
        for j in range(i + 1, n):
            if nodes[j].pos - nodes[i].pos > U + EPS:
                break
            if dist(i, j) <= U + EPS:
                succ[i].append(j)
    arrive_from: list[list[int]] = [[EMPTY] for _ in range(n)]
    for i in range(n - 1):
        for j in succ[i]:
            if j != t and nodes[i].price < nodes[j].price:
                arrive_from[j].append(i)

    bounded = max_stops is not None
    budget = max_stops if max_stops is not None else 0
    qs = range(budget + 1) if bounded else range(1)
    INF = math.inf
    # best[(u, w, q)]: cheapest spend (price x miles) from u to t, having arrived at u
    # with fuel left over from a fill-up at w (EMPTY = none), with at most q more stops.
    best: dict[tuple[int, int, int], float] = {}
    choice: dict[tuple[int, int, int], tuple[int, float]] = {}

    def fuel_on_arrival(u: int, w: int) -> float:
        return 0.0 if w == EMPTY else U - dist(w, u)

    # Arriving at u with g in the tank, the three kinds of next hop cost:
    #   pricier v : (U - g) c(u) + A(v, u)        -> best v does not depend on g
    #   cheaper v : (d(u,v) - g) c(u) + A(v, 0)   for d(u,v) >= g
    #               -> suffix-min of d(u,v) c(u) + A(v, 0) over v sorted by d(u,v)
    #   finish    : max(0, d(u,t) - g) c(u)
    # so each state is answered in O(log W) instead of O(W).
    for u in range(n - 2, -1, -1):
        cu = nodes[u].price
        stops_here = 1 if bounded and u != 0 else 0  # the virtual start is free
        d_t = dist(u, t) if t in succ[u] else None
        for q in qs:
            if q < stops_here:
                continue
            rest = q - stops_here
            pricier_best, pricier_v = INF, -1
            cheaper: list[tuple[float, float, int]] = []  # (d, d*c(u) + A(v,0), v)
            for v in succ[u]:
                if v == t:
                    continue
                d = dist(u, v)
                if nodes[v].price <= cu:
                    sub = best.get((v, EMPTY, rest), INF)
                    if sub < INF:
                        cheaper.append((d, d * cu + sub, v))
                else:
                    sub = best.get((v, u, rest), INF)
                    if sub < INF and U * cu + sub < pricier_best - 1e-12:
                        pricier_best, pricier_v = U * cu + sub, v
            cheaper.sort()
            dists = [c[0] for c in cheaper]
            suffix: list[tuple[float, int]] = [(INF, -1)] * (len(cheaper) + 1)
            for k in range(len(cheaper) - 1, -1, -1):
                val, v = cheaper[k][1], cheaper[k][2]
                suffix[k] = (val, v) if val < suffix[k + 1][0] - 1e-12 else suffix[k + 1]

            for w in arrive_from[u]:
                g = fuel_on_arrival(u, w)
                top, pick = INF, (t, 0.0)
                if d_t is not None:
                    top, pick = max(0.0, d_t - g) * cu, (t, max(0.0, d_t - g))
                k = bisect.bisect_left(dists, g - EPS)
                val, v = suffix[k]
                if v >= 0 and val - g * cu < top - 1e-12:
                    top, pick = val - g * cu, (v, max(0.0, dist(u, v) - g))
                if pricier_v >= 0 and pricier_best - g * cu < top - 1e-12:
                    top, pick = pricier_best - g * cu, (pricier_v, U - g)
                if top < INF:
                    best[(u, w, q)] = top + (stop_penalty if u != 0 else 0.0)
                    choice[(u, w, q)] = pick

    start_key = (0, EMPTY, budget)
    if start_key not in best:
        raise _gap(nodes, succ, U)

    purchases: list[Purchase] = []
    u, w, q = start_key
    while u != t:
        v, buy = choice[(u, w, q)]
        station = nodes[u].candidate
        if station is not None and buy > EPS:
            purchases.append(Purchase(candidate=station, miles=buy))
        if bounded and u != 0:
            q -= 1
        if v == t:
            break
        w = u if nodes[v].price > nodes[u].price else EMPTY
        u = v
    return Plan(purchases=purchases, route_mi=route_mi, start_fuel_mi=start_fuel_mi)


def _gap(nodes: list[_Node], succ: list[list[int]], capacity: float) -> Infeasible:
    reachable = {0}
    for i in range(len(nodes)):
        if i in reachable:
            reachable.update(succ[i])
    last = max(reachable)
    start = max(nodes[last].pos, 0.0)
    # The stretch with no usable fuel ends at the next station that is meaningfully
    # further along (stations at ~the same mile are the ones we couldn't reach).
    after = [nd.pos for nd in nodes[last + 1 : -1] if nd.pos > start + 0.05]
    return Infeasible(start, after[0] if after else nodes[-1].pos)

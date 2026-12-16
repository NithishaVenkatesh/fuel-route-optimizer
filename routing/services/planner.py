"""Trip planning: endpoints -> route -> candidate stations -> optimal purchases."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from routing.data.stations import StationStore
from routing.geo.corridor import Matches, match_stations
from routing.geo.detour import estimate_detour_mi
from routing.geo.endpoints import Point
from routing.optimizer.dp import plan_with_detours
from routing.optimizer.types import Candidate, Infeasible, Plan, TooFewStops
from routing.upstream.ors import Route

from .routes import CallLog, RouteService

CENTS = Decimal("0.01")


@dataclass(frozen=True)
class Vehicle:
    range_mi: float = 500.0
    mpg: float = 10.0

    @property
    def tank_gal(self) -> float:
        return self.range_mi / self.mpg


@dataclass(frozen=True)
class TripRequest:
    start: str
    finish: str
    start_fuel_fraction: float = 1.0
    max_stops: int | None = None
    corridor_mi: float = 3.0
    # A stop has to save more than this to be worth pulling off the highway. With
    # falling prices the pure optimum makes many tiny top-ups; 0 gives that optimum.
    stop_penalty_usd: float = 5.0


@dataclass(frozen=True)
class Stop:
    index: int  # into the station store
    position_mi: float
    offroute_mi: float  # straight line from the route
    detour_mi: float  # extra miles driven for this stop, out and back
    gallons: Decimal
    cost: Decimal


@dataclass
class Trip:
    start: Point
    finish: Point
    route: Route
    stops: list[Stop]
    purchased_gallons: Decimal
    purchased_cost: Decimal
    starting_fuel_used_gallons: Decimal
    starting_fuel_value: Decimal
    reference_price: Decimal
    total_gallons: Decimal
    total_cost: Decimal
    arrival_fuel_gallons: Decimal
    candidates_considered: int
    calls: CallLog
    timings_ms: dict[str, float] = field(default_factory=dict)


def money(x: float | Decimal) -> Decimal:
    return Decimal(str(x)).quantize(CENTS, rounding=ROUND_HALF_UP)


def gallons(x: float) -> Decimal:
    return Decimal(str(x)).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)


@dataclass
class Planner:
    routes: RouteService
    stations: StationStore
    vehicle: Vehicle = field(default_factory=Vehicle)

    def plan(self, req: TripRequest) -> Trip:
        t0 = time.perf_counter()
        log = CallLog()
        timings: dict[str, float] = {}

        a, b = self.routes.resolve_pair(req.start, req.finish, log)
        timings["resolve"] = _ms(t0)
        t1 = time.perf_counter()
        route = self.routes.route(a, b, log)
        timings["route"] = _ms(t1)

        t2 = time.perf_counter()
        m = match_stations(
            route.lat, route.lon, self.stations.points, req.corridor_mi, route.distance_mi
        )
        # Candidate.detour_mi is one leg (out, or back); the estimate is the round trip.
        legs = estimate_detour_mi(m.offroute_mi) / 2
        cands = [
            Candidate(
                key=k,
                position_mi=float(m.position_mi[k]),
                price=float(self.stations.price[m.station[k]]),
                detour_mi=float(legs[k]),
            )
            for k in range(len(m.station))
        ]
        timings["match"] = _ms(t2)

        t3 = time.perf_counter()
        # "Empty" means on reserve: enough to reach a pump at the edge of the corridor.
        # Without it no off-road station at the origin is reachable from a dry tank.
        reserve_mi = min(float(estimate_detour_mi(req.corridor_mi)), self.vehicle.range_mi)
        start_fuel_mi = max(req.start_fuel_fraction * self.vehicle.range_mi, reserve_mi)
        penalty = req.stop_penalty_usd * self.vehicle.mpg  # dollars -> price x miles
        plan = self._optimise(cands, route.distance_mi, start_fuel_mi, req.max_stops, penalty)
        timings["optimise"] = _ms(t3)

        trip = self._account(a, b, route, plan, m, len(cands), log, start_fuel_mi)
        timings["total"] = _ms(t0)
        trip.timings_ms = timings
        return trip

    def _optimise(
        self,
        cands: list[Candidate],
        route_mi: float,
        start_fuel_mi: float,
        max_stops: int | None,
        penalty: float,
    ) -> Plan:
        cap = self.vehicle.range_mi
        try:
            return plan_with_detours(cands, route_mi, cap, start_fuel_mi, max_stops, penalty)
        except Infeasible:
            if max_stops is None:
                raise
        # Infeasible under the cap. If it's infeasible outright, that gap is the real
        # answer; otherwise find the smallest cap that works (binary search).
        free = plan_with_detours(cands, route_mi, cap, start_fuel_mi)
        lo, hi = max_stops + 1, max(len(free.purchases), max_stops + 1)
        while lo < hi:
            mid = (lo + hi) // 2
            try:
                plan_with_detours(cands, route_mi, cap, start_fuel_mi, mid)
                hi = mid
            except Infeasible:
                lo = mid + 1
        raise TooFewStops(max_stops, lo)

    def _account(
        self,
        a: Point,
        b: Point,
        route: Route,
        plan: Plan,
        m: Matches,
        n_cands: int,
        log: CallLog,
        start_fuel_mi: float,
    ) -> Trip:
        v = self.vehicle
        stops = []
        for p in sorted(plan.purchases, key=lambda p: p.candidate.position_mi):
            c = p.candidate
            stops.append(
                Stop(
                    index=int(m.station[c.key]),
                    position_mi=c.position_mi,
                    offroute_mi=float(m.offroute_mi[c.key]),
                    detour_mi=2 * c.detour_mi,
                    gallons=gallons(p.gallons(v.mpg)),
                    cost=money(p.cost(v.mpg)),
                )
            )
        burned_mi = route.distance_mi + sum(2 * p.candidate.detour_mi for p in plan.purchases)
        purchased_mi = plan.purchased_miles()
        start_used_mi = max(0.0, min(start_fuel_mi, burned_mi - purchased_mi))
        arrival_mi = max(0.0, start_fuel_mi + purchased_mi - burned_mi)
        ref = self.stations.reference_price(a.lat, a.lon)

        purchased_cost = sum((s.cost for s in stops), Decimal("0.00"))
        start_value = money(start_used_mi / v.mpg * ref)
        return Trip(
            start=a,
            finish=b,
            route=route,
            stops=stops,
            purchased_gallons=sum((s.gallons for s in stops), Decimal("0.000")),
            purchased_cost=purchased_cost,
            starting_fuel_used_gallons=gallons(start_used_mi / v.mpg),
            starting_fuel_value=start_value,
            reference_price=Decimal(str(ref)).quantize(Decimal("0.001")),
            total_gallons=gallons(burned_mi / v.mpg),
            total_cost=purchased_cost + start_value,
            arrival_fuel_gallons=gallons(arrival_mi / v.mpg),
            candidates_considered=n_cands,
            calls=log,
        )


def _ms(since: float) -> float:
    return round((time.perf_counter() - since) * 1000, 2)

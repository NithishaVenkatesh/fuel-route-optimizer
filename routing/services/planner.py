"""Trip planning: endpoints -> route -> candidate stations -> optimal purchases."""

from __future__ import annotations

import time
from dataclasses import dataclass, field, replace
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from routing.data.stations import StationStore
from routing.geo.corridor import Matches, match_stations
from routing.geo.detour import estimate_detour_mi
from routing.geo.endpoints import Point
from routing.optimizer.dp import plan_with_detours
from routing.optimizer.types import Candidate, Infeasible, Plan, TooFewStops
from routing.upstream.ors import NoRoute, Route, Unavailable
from routing.upstream.ors import Vehicle as VehicleKind

from .odometer import Odometer
from .routes import MATRIX_STATIONS, CallLog, DetourQuery, RouteService, route_miles

DetourMode = Literal["road", "estimate"]
# Road mode: at most this many matrix calls per request (1 is typical, 2 when
# real detours change which stations win).
MATRIX_ROUNDS = 2
# The assignment: "one call to the map/route API is ideal, two or three is
# acceptable". Geocodes and the route come first; detour measuring only spends
# what is left of this, and otherwise the request uses the calibrated estimate.
MAX_PROVIDER_CALLS = 3
# A station can replace a chosen stop if it is this close along the route and
# not much pricier (a shorter detour can make up a few cents).
RIVAL_WINDOW_MI = 100.0
RIVAL_PRICE_SLACK = 0.10
# The fewer-stops alternative weighs each stop at this many dollars.
FEWER_STOPS_USD = 5.0

# The route is truck-legal, but the price sheet does not say which stations a
# tractor-trailer can pull into (36% are truck-stop chains; most others are unknown).
TRUCK_ACCESS_NOTE = (
    "fuel stops are chosen by price and are not checked for truck access; "
    "some may not fit a tractor-trailer"
)

CENTS = Decimal("0.01")


@dataclass(frozen=True)
class Vehicle:
    range_mi: float = 500.0
    mpg: float = 10.0


@dataclass(frozen=True)
class TripRequest:
    start: str
    finish: str
    start_fuel_fraction: float = 1.0
    max_stops: int | None = None
    corridor_mi: float = 3.0
    # A stop has to save more than this to be worth pulling off the highway. 0 (the
    # default) is the true cheapest plan; with falling prices it can include small
    # top-ups, so the response also offers a fewer-stops plan (FEWER_STOPS_USD).
    stop_penalty_usd: float = 0.0
    # "road": measure the chosen stops' detours on the road network (one extra
    # provider call, two at most). "estimate": the calibrated curve, no extra call.
    detour_mode: DetourMode = "road"
    # Ask the router for a route that never leaves the US. Off by default: the
    # fastest route between two US points can cross Canada (Detroit to Buffalo
    # through Ontario), and Alaska can only be reached through it.
    stay_in_us: bool = False
    # Ask for a road-only route. Off by default: a ferry is part of the fastest route
    # where it is (Cape May to Lewes). Ferry miles burn no fuel either way.
    avoid_ferries: bool = False
    # "truck" (default): a 10 mpg vehicle is a truck, so it is routed as a US
    # tractor-trailer, off parkways and under-height bridges. "car": the car profile.
    vehicle: VehicleKind = "truck"


@dataclass(frozen=True)
class Stop:
    index: int  # into the station store
    position_mi: float
    offroute_mi: float  # straight line from the route
    detour_mi: float  # extra miles driven for this stop, out and back
    detour_source: str  # "road" (measured) or "estimate"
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
    detour_mode: DetourMode = "road"
    warnings: list[str] = field(default_factory=list)
    # The same trip with each stop weighed at FEWER_STOPS_USD, when that makes fewer
    # stops than this plan; None otherwise.
    fewer_stops: Trip | None = None
    timings_ms: dict[str, float] = field(default_factory=dict)
    ferries: tuple[tuple[float, float], ...] = ()  # (from, to) route miles
    vehicle: VehicleKind = "truck"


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
        try:
            route = self.routes.route(
                a,
                b,
                log,
                stay_in_us=req.stay_in_us,
                avoid_ferries=req.avoid_ferries,
                vehicle=req.vehicle,
            )
        except NoRoute as exc:
            if req.stay_in_us or req.avoid_ferries:
                limits = [
                    *(["stays inside the United States"] if req.stay_in_us else []),
                    *(["avoids ferries"] if req.avoid_ferries else []),
                ]
                raise NoRoute(f"no road between these points {' and '.join(limits)}") from exc
            raise
        timings["route"] = _ms(t1)
        odometer = Odometer.of(route)
        try:
            return self._plan_on(route, odometer, a, b, req, log, timings, t0)
        except Infeasible as e:  # the optimiser works in driven miles; report route miles
            raise Infeasible(odometer.real(e.gap_start_mi), odometer.real(e.gap_end_mi)) from e

    def _plan_on(
        self,
        route: Route,
        odometer: Odometer,
        a: Point,
        b: Point,
        req: TripRequest,
        log: CallLog,
        timings: dict[str, float],
        t0: float,
    ) -> Trip:

        t2 = time.perf_counter()
        m = match_stations(
            route.lat, route.lon, self.stations.points, req.corridor_mi, route.distance_mi
        )
        # Candidate.detour_mi is one leg (out, or back); the estimate is the round trip.
        # Candidates are placed in driven miles (ferries excluded); a station next to
        # the water while the car is on the ferry can't be used.
        legs = estimate_detour_mi(m.offroute_mi) / 2
        driven = odometer.driven(m.position_mi)
        afloat = odometer.on_ferry(m.position_mi)
        cands = [
            Candidate(
                key=k,
                position_mi=float(driven[k]),
                price=float(self.stations.price[m.station[k]]),
                detour_mi=float(legs[k]),
            )
            for k in range(len(m.station))
            if not afloat[k]
        ]
        timings["match"] = _ms(t2)

        t3 = time.perf_counter()
        plan, start_fuel_mi = self._solve(cands, route, req)
        timings["optimise"] = _ms(t3)

        measured: dict[int, float | None] = {}
        warnings: list[str] = []
        if req.detour_mode == "road":
            t4 = time.perf_counter()
            cands, plan, start_fuel_mi = self._measure_detours(
                cands, plan, start_fuel_mi, route, m, req, log, measured, warnings
            )
            timings["detours"] = _ms(t4)

        trip = self._account(a, b, route, plan, m, len(cands), log, start_fuel_mi, measured)
        trip.fewer_stops = self._fewer_stops(a, b, route, plan, cands, m, req, log, measured)
        trip.detour_mode = req.detour_mode
        trip.vehicle = req.vehicle
        trip.ferries = odometer.ferries
        trip.warnings = [
            *_ferry_notes(route, odometer),
            *_border_notes(route, trip, self.stations),
            *warnings,
            *([TRUCK_ACCESS_NOTE] if req.vehicle == "truck" and trip.stops else []),
        ]
        timings["total"] = _ms(t0)
        trip.timings_ms = timings
        return trip

    def _solve(self, cands: list[Candidate], route: Route, req: TripRequest) -> tuple[Plan, float]:
        # "Empty" means on reserve: enough to reach a pump at the edge of the corridor,
        # or the nearest pump at the origin if its (measured) detour is longer.
        # Without it no off-road station at the origin is reachable from a dry tank.
        doorstep = [c.position_mi + c.detour_mi for c in cands if c.position_mi <= req.corridor_mi]
        reserve_mi = float(estimate_detour_mi(req.corridor_mi))
        if doorstep:
            reserve_mi = max(reserve_mi, min(doorstep))
        reserve_mi = min(reserve_mi, self.vehicle.range_mi)
        start_fuel_mi = max(req.start_fuel_fraction * self.vehicle.range_mi, reserve_mi)
        penalty = req.stop_penalty_usd * self.vehicle.mpg  # dollars -> price x miles
        plan = self._optimise(cands, route.driving_mi, start_fuel_mi, req.max_stops, penalty)
        return plan, start_fuel_mi

    def _fewer_stops(
        self,
        a: Point,
        b: Point,
        route: Route,
        plan: Plan,
        cands: list[Candidate],
        m: Matches,
        req: TripRequest,
        log: CallLog,
        measured: dict[int, float | None],
    ) -> Trip | None:
        """The same trip with each stop weighed at FEWER_STOPS_USD, if that saves stops.

        Uses the candidates as they are now (measured detours included); makes no
        provider call. A few dollars more for half the stops is often the better trip.
        """
        if req.stop_penalty_usd >= FEWER_STOPS_USD or len(plan.purchases) < 2:
            return None
        try:
            alt, start_mi = self._solve(
                cands, route, replace(req, stop_penalty_usd=FEWER_STOPS_USD)
            )
        except (Infeasible, TooFewStops):
            return None
        if len(alt.purchases) >= len(plan.purchases):
            return None
        return self._account(a, b, route, alt, m, len(cands), log, start_mi, measured)

    def _measure_detours(
        self,
        cands: list[Candidate],
        plan: Plan,
        start_fuel_mi: float,
        route: Route,
        m: Matches,
        req: TripRequest,
        log: CallLog,
        measured: dict[int, float | None],
        warnings: list[str],
    ) -> tuple[list[Candidate], Plan, float]:
        """Replace estimated detours with measured ones where they can matter.

        Round 1 measures the chosen stops and their closest rivals in one call, then
        re-plans. Round 2 runs only if the new plan picked a station that has not
        been measured. Stations never measured keep the calibrated estimate.
        """
        out_of_calls = False
        for _ in range(MATRIX_ROUNDS):
            ask = _to_measure(cands, plan, measured)
            if not ask:
                break
            if log.external_calls >= MAX_PROVIDER_CALLS:
                out_of_calls = True
                break
            queries = [
                DetourQuery(
                    position_mi=float(m.position_mi[k]),  # route miles, to find it on the line
                    offroute_mi=float(m.offroute_mi[k]),
                    lat=float(self.stations.lat[m.station[k]]),
                    lon=float(self.stations.lon[m.station[k]]),
                )
                for k in ask
            ]
            try:
                real = self.routes.road_detours(route, queries, log, req.vehicle)
            except Unavailable as exc:
                warnings.append(f"road detours unavailable ({exc}); used the calibrated estimate")
                return cands, plan, start_fuel_mi
            measured.update(zip(ask, real, strict=True))
            cands = [
                replace(c, detour_mi=v / 2) if (v := measured.get(c.key)) is not None else c
                for c in cands
            ]
            plan, start_fuel_mi = self._solve(cands, route, req)
        if note := _estimated_stops_note(plan, measured, out_of_calls):
            warnings.append(note)
        return cands, plan, start_fuel_mi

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
        measured: dict[int, float | None],
    ) -> Trip:
        v = self.vehicle
        stops = []
        for p in sorted(plan.purchases, key=lambda p: p.candidate.position_mi):
            c = p.candidate
            stops.append(
                Stop(
                    index=int(m.station[c.key]),
                    position_mi=float(m.position_mi[c.key]),  # route miles, as shown
                    offroute_mi=float(m.offroute_mi[c.key]),
                    detour_mi=2 * c.detour_mi,
                    detour_source="road" if measured.get(c.key) is not None else "estimate",
                    gallons=gallons(p.gallons(v.mpg)),
                    cost=money(p.cost(v.mpg)),
                )
            )
        burned_mi = route.driving_mi + sum(2 * p.candidate.detour_mi for p in plan.purchases)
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


def _spans_mi(route: Route, spans: list[tuple[int, int]]) -> list[tuple[float, float]]:
    cum = route_miles(route)
    return [(float(cum[a]), float(cum[b])) for a, b in spans]


def _where(spans: list[tuple[float, float]]) -> str:
    return ", ".join(f"mile {a:.0f}-{b:.0f}" for a, b in spans)


def _ferry_notes(route: Route, odometer: Odometer) -> list[str]:
    if not odometer.ferries:
        return []
    return [
        f"the route crosses {route.ferry_mi:.0f} mi by ferry ({_where(list(odometer.ferries))}); "
        "ferry miles use no fuel and fares are not included; "
        "add avoid_ferries=true for a road-only route"
    ]


def _border_notes(route: Route, trip: Trip, stations: StationStore) -> list[str]:
    """Say when the route leaves the US (per the router), and which stops are abroad."""
    notes = []
    for country in dict.fromkeys(c for _, _, c in route.abroad):
        spans = _spans_mi(route, [(a, b) for a, b, c in route.abroad if c == country])
        miles = sum(b - a for a, b in spans)
        notes.append(
            f"the route passes through {country} for {miles:.0f} mi ({_where(spans)}); "
            "add stay_in_us=true for a route that does not"
        )
    for n, s in enumerate(trip.stops, start=1):
        if stations.country[s.index] != "US":
            notes.append(
                f"stop {n} ({stations.name[s.index]}, {stations.city[s.index]}, "
                f"{stations.state[s.index]}) is in Canada"
            )
    return notes


def _estimated_stops_note(
    plan: Plan, measured: dict[int, float | None], out_of_calls: bool
) -> str | None:
    """Say how many of the chosen stops still have an estimated detour, and why."""
    keys = [p.candidate.key for p in plan.purchases]
    estimated = [k for k in keys if measured.get(k) is None]
    if not estimated:
        return None
    if out_of_calls:
        why = f"the request had used its {MAX_PROVIDER_CALLS} provider calls"
    elif all(k in measured for k in estimated):
        why = "the road network could not reach the station"
    else:
        why = f"the re-planned route chose new stations after {MATRIX_ROUNDS} measuring rounds"
    return f"{len(estimated)} of {len(keys)} stop detours estimated, not measured: {why}"


def _to_measure(cands: list[Candidate], plan: Plan, measured: dict[int, float | None]) -> list[int]:
    """Which candidates to measure next: unmeasured chosen stops, then rivals.

    Returns [] once every chosen stop has been measured. Rivals are taken
    round-robin across the chosen stops, cheapest first, so each stop gets a
    fair share of the call.
    """
    stops = [p.candidate for p in plan.purchases]
    if all(s.key in measured for s in stops):
        return []
    ask = [s.key for s in stops if s.key not in measured][:MATRIX_STATIONS]
    taken = set(ask)
    queues = []
    for s in stops:
        rivals = sorted(
            (
                c
                for c in cands
                if c.key not in measured
                and abs(c.position_mi - s.position_mi) <= RIVAL_WINDOW_MI
                and c.price <= s.price + RIVAL_PRICE_SLACK
            ),
            key=lambda c: (c.price, c.detour_mi),
        )
        queues.append(iter(rivals))
    while len(ask) < MATRIX_STATIONS and queues:
        for q in list(queues):
            c = next((c for c in q if c.key not in taken), None)
            if c is None:
                queues.remove(q)
                continue
            ask.append(c.key)
            taken.add(c.key)
            if len(ask) == MATRIX_STATIONS:
                break
    return ask


def _ms(since: float) -> float:
    return round((time.perf_counter() - since) * 1000, 2)

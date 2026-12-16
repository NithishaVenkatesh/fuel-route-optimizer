import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from routing.optimizer.dp import plan_with_detours
from routing.optimizer.types import Candidate, Infeasible
from tests.reference_greedy import plan_on_route

from .oracle import brute_force_cost

U = 500.0


def c(key, pos, price, detour=0.0):
    return Candidate(key=key, position_mi=pos, price=price, detour_mi=detour)


def keys(plan):
    return [p.candidate.key for p in plan.purchases]


def test_detour_can_make_the_nearer_pricier_station_win():
    # Station 2 is 1 cent cheaper but 20 miles off the road: the 40-mile round trip
    # costs more than it saves on a 300-mile purchase.
    cands = [c(1, 0, 3.00), c(2, 0, 2.99, detour=20)]
    plan = plan_with_detours(cands, route_mi=300, capacity_mi=U, start_fuel_mi=0)
    assert keys(plan) == [1]


def test_detour_is_worth_it_when_the_saving_is_large():
    cands = [c(1, 0, 4.00), c(2, 0, 3.00, detour=5)]
    # 5 miles of start fuel just reaches the pump; then 5 back + 300 to go.
    plan = plan_with_detours(cands, route_mi=300, capacity_mi=U, start_fuel_mi=5)
    assert keys(plan) == [2]
    assert plan.purchases[0].miles == pytest.approx(305)


def test_same_position_visits_pricier_first():
    # Empty at mile 0: a pricier on-road pump and a cheaper one 1 mile off the road.
    # Buy 1 mile at the pricey pump to reach the cheap one, then fill there.
    cands = [c(1, 0, 1.2), c(2, 0, 1.0, detour=1)]
    plan = plan_with_detours(cands, route_mi=12, capacity_mi=13, start_fuel_mi=0)
    assert [(p.candidate.key, round(p.miles, 6)) for p in plan.purchases] == [(1, 1.0), (2, 13.0)]


def test_detour_consumes_range():
    # 495 on-route miles plus a 2x5 detour do not fit in one 500-mile tank.
    cands = [c(1, 0, 3.0, detour=5)]
    with pytest.raises(Infeasible):
        plan_with_detours(cands, route_mi=495, capacity_mi=U, start_fuel_mi=0)


def test_start_fuel_variants():
    cands = [c(1, 100, 3.0), c(2, 400, 3.5)]
    full = plan_with_detours(cands, route_mi=700, capacity_mi=U, start_fuel_mi=U)
    half = plan_with_detours(cands, route_mi=700, capacity_mi=U, start_fuel_mi=U / 2)
    assert full.cost(10) <= half.cost(10)
    assert full.purchased_miles() == pytest.approx(200)
    assert half.purchased_miles() == pytest.approx(450)


def test_max_stops_trades_cost_for_fewer_stops():
    cands = [c(i, i * 50, 5.0 - i * 0.1) for i in range(10)]
    free = plan_with_detours(cands, route_mi=500, capacity_mi=U, start_fuel_mi=0)
    capped = plan_with_detours(cands, route_mi=500, capacity_mi=U, start_fuel_mi=0, max_stops=2)
    assert len(free.purchases) == 10
    assert len(capped.purchases) <= 2
    assert capped.cost(1) >= free.cost(1) - 1e-9


def test_max_stops_zero_only_if_start_fuel_suffices():
    assert plan_with_detours([], route_mi=100, capacity_mi=U, start_fuel_mi=U, max_stops=0)
    with pytest.raises(Infeasible):
        plan_with_detours([c(1, 0, 3)], route_mi=600, capacity_mi=U, start_fuel_mi=U, max_stops=0)


def test_infeasible_gap_is_located():
    with pytest.raises(Infeasible) as err:
        plan_with_detours(
            [c(1, 0, 3.0), c(2, 300, 3.0)], route_mi=900, capacity_mi=U, start_fuel_mi=0
        )
    assert err.value.gap_start_mi == 300


@st.composite
def instances(draw, detours):
    route = draw(st.integers(1, 80))
    cap = draw(st.integers(5, 30))
    n = draw(st.integers(1, 9))
    pos = draw(st.lists(st.integers(0, route), min_size=n, max_size=n))
    price = draw(st.lists(st.integers(10, 60), min_size=n, max_size=n))
    det = draw(st.lists(st.integers(0, 3 if detours else 0), min_size=n, max_size=n))
    start = draw(st.integers(0, cap))
    cands = [c(i, pos[i], price[i] / 10, det[i]) for i in range(n)]
    return cands, route, cap, start


def _cost_or_inf(fn, *args, **kw):
    try:
        return fn(*args, **kw).cost(1.0)
    except Infeasible:
        return math.inf


@settings(max_examples=400, deadline=None)
@given(instances(detours=False))
def test_agrees_with_greedy_when_everything_is_on_the_route(inst):
    cands, route, cap, start = inst
    a = _cost_or_inf(plan_with_detours, cands, route, cap, start)
    b = _cost_or_inf(plan_on_route, cands, route, cap, start)
    assert a == pytest.approx(b, abs=1e-6) or a == b == math.inf


@settings(max_examples=400, deadline=None)
@given(instances(detours=True))
def test_matches_brute_force_with_detours(inst):
    cands, route, cap, start = inst
    got = _cost_or_inf(plan_with_detours, cands, route, cap, start)
    want = brute_force_cost(cands, route, cap, start)
    assert got == pytest.approx(want, abs=1e-6) or got == want == math.inf


@settings(max_examples=300, deadline=None)
@given(instances(detours=True), st.integers(0, 3))
def test_max_stops_matches_brute_force(inst, max_stops):
    cands, route, cap, start = inst
    got = _cost_or_inf(plan_with_detours, cands, route, cap, start, max_stops=max_stops)
    want = brute_force_cost(cands, route, cap, start, max_stops=max_stops)
    assert got == pytest.approx(want, abs=1e-6) or got == want == math.inf


def test_stop_penalty_drops_tiny_top_ups():
    # Prices fall 10 cents every 50 miles: the pure optimum stops at all 10 stations.
    cands = [c(i, i * 50, 5.0 - i * 0.1) for i in range(10)]
    free = plan_with_detours(cands, route_mi=500, capacity_mi=U, start_fuel_mi=0)
    # $5 per stop at 10 mpg = 50 in price x miles units.
    penalised = plan_with_detours(cands, 500, U, 0, stop_penalty=50.0)
    assert len(free.purchases) == 10
    assert len(penalised.purchases) < 10
    assert penalised.cost(10) >= free.cost(10)  # reported cost is fuel only
    assert penalised.cost(10) + 5 * len(penalised.purchases) <= free.cost(10) + 5 * 10 + 1e-9


@settings(max_examples=300, deadline=None)
@given(instances(detours=True), st.sampled_from([0.0, 0.5, 3.0, 20.0]))
def test_stop_penalty_matches_brute_force(inst, penalty):
    cands, route, cap, start = inst
    try:
        plan = plan_with_detours(cands, route, cap, start, stop_penalty=penalty)
        got = plan.cost(1.0) + penalty * len(plan.purchases)
    except Infeasible:
        got = math.inf
    want = brute_force_cost(cands, route, cap, start, stop_penalty=penalty)
    assert got == pytest.approx(want, abs=1e-6) or got == want == math.inf


def test_planner_reports_the_least_number_of_stops_that_works():
    # Stations every 100 mi over 3,000 mi from an empty tank: at least 6 stops
    # (miles 0, 500, ..., 2500). The cheapest plan uses more, so the search for the
    # least feasible cap has to move up from below as well as down from above.
    from routing.optimizer.types import TooFewStops
    from routing.services.planner import Planner

    cands = [c(k, 100.0 * k, 3.0 + (k % 3) * 0.2) for k in range(30)]
    planner = Planner(routes=None, stations=None)  # type: ignore[arg-type]
    free = planner._optimise(cands, 3000.0, 0.0, None, 0.0)
    assert len(free.purchases) > 6
    with pytest.raises(TooFewStops) as e:
        planner._optimise(cands, 3000.0, 0.0, 1, 0.0)
    assert e.value.needed == 6

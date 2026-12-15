import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from routing.optimizer.greedy import plan_on_route
from routing.optimizer.types import Candidate, Infeasible

from .oracle import brute_force_cost

U = 500.0


def c(key, pos, price, detour=0.0):
    return Candidate(key=key, position_mi=pos, price=price, detour_mi=detour)


def stops(plan):
    return [(p.candidate.key, round(p.miles, 6)) for p in plan.purchases]


def test_short_trip_on_full_tank_needs_no_stops():
    plan = plan_on_route([c(1, 100, 3.0)], route_mi=400, capacity_mi=U, start_fuel_mi=U)
    assert plan.purchases == []
    assert plan.cost(10) == 0


def test_same_start_and_finish():
    plan = plan_on_route([], route_mi=0, capacity_mi=U, start_fuel_mi=0)
    assert plan.purchases == []


def test_cheaper_station_ahead_means_partial_fill():
    # Empty at an expensive station; a cheaper one is 100 mi on: buy exactly 100 mi.
    plan = plan_on_route(
        [c(1, 0, 4.0), c(2, 100, 3.0)], route_mi=550, capacity_mi=U, start_fuel_mi=0
    )
    assert stops(plan) == [(1, 100.0), (2, 450.0)]


def test_pricier_station_ahead_means_fill_up():
    plan = plan_on_route(
        [c(1, 0, 3.0), c(2, 400, 4.0)], route_mi=700, capacity_mi=U, start_fuel_mi=0
    )
    # Fill all 500 at the cheap station, then only the remaining 200 at the pricey one.
    assert stops(plan) == [(1, 500.0), (2, 200.0)]


def test_ties_go_toward_the_destination():
    plan = plan_on_route(
        [c(1, 0, 3.0), c(2, 200, 3.5), c(3, 450, 3.5)],
        route_mi=900,
        capacity_mi=U,
        start_fuel_mi=0,
    )
    assert [k for k, _ in stops(plan)][:2] == [1, 3]


def test_falling_prices_cause_many_small_stops():
    cands = [c(i, i * 50, 5.0 - i * 0.1) for i in range(10)]
    plan = plan_on_route(cands, route_mi=500, capacity_mi=U, start_fuel_mi=0)
    assert len(plan.purchases) == 10
    assert all(math.isclose(p.miles, 50) for p in plan.purchases)


def test_gap_of_exactly_one_tank_is_feasible():
    plan = plan_on_route([c(1, 0, 3.0)], route_mi=500, capacity_mi=U, start_fuel_mi=0)
    assert stops(plan) == [(1, 500.0)]


def test_gap_just_over_one_tank_is_infeasible_and_located():
    with pytest.raises(Infeasible) as err:
        plan_on_route(
            [c(1, 0, 3.0), c(2, 300, 3.0)], route_mi=800.001, capacity_mi=U, start_fuel_mi=0
        )
    assert (err.value.gap_start_mi, err.value.gap_end_mi) == (300, 800.001)


def test_empty_start_with_no_station_at_origin_is_infeasible():
    with pytest.raises(Infeasible) as err:
        plan_on_route([c(1, 10, 3.0)], route_mi=100, capacity_mi=U, start_fuel_mi=0)
    assert err.value.gap_start_mi == 0


def test_start_fuel_is_used_before_buying():
    plan = plan_on_route(
        [c(1, 100, 3.0), c(2, 300, 4.0)], route_mi=700, capacity_mi=U, start_fuel_mi=250
    )
    # Reach the cheap station at 100 with 150 left, fill up, top up 100 at the pricey one.
    assert stops(plan) == [(1, 350.0), (2, 100.0)]
    assert plan.purchased_miles() + plan.start_fuel_mi >= plan.route_mi


def test_never_buys_more_than_needed():
    plan = plan_on_route([c(1, 0, 3.0)], route_mi=120, capacity_mi=U, start_fuel_mi=0)
    assert stops(plan) == [(1, 120.0)]


def test_stations_off_the_ends_are_ignored():
    plan = plan_on_route(
        [c(1, -5, 1.0), c(2, 0, 3.0), c(3, 900, 1.0)], route_mi=200, capacity_mi=U, start_fuel_mi=0
    )
    assert stops(plan) == [(2, 200.0)]


@pytest.mark.parametrize("bad", [-1, 501])
def test_start_fuel_bounds(bad):
    with pytest.raises(ValueError):
        plan_on_route([], route_mi=10, capacity_mi=U, start_fuel_mi=bad)


@st.composite
def instances(draw):
    route = draw(st.integers(1, 80))
    cap = draw(st.integers(5, 30))
    n = draw(st.integers(1, 10))
    positions = draw(st.lists(st.integers(0, route), min_size=n, max_size=n))
    prices = draw(st.lists(st.integers(10, 60), min_size=n, max_size=n))
    start = draw(st.integers(0, cap))
    return positions, prices, route, cap, start


@settings(max_examples=400, deadline=None)
@given(instances())
def test_matches_brute_force(inst):
    positions, prices, route, cap, start = inst
    start = min(start, cap)
    cands = [c(i, p, pr / 10) for i, (p, pr) in enumerate(zip(positions, prices, strict=True))]
    expected = brute_force_cost(cands, route, cap, start)
    try:
        plan = plan_on_route(cands, route_mi=route, capacity_mi=cap, start_fuel_mi=start)
    except Infeasible:
        assert expected == math.inf
        return
    assert plan.cost(1.0) == pytest.approx(expected, abs=1e-6)
    # Feasibility: walking the plan never runs dry.
    fuel, at = float(start), 0.0
    for p in sorted(plan.purchases, key=lambda p: p.candidate.position_mi):
        fuel -= p.candidate.position_mi - at
        assert fuel >= -1e-9
        fuel += p.miles
        assert fuel <= cap + 1e-9
        at = p.candidate.position_mi
    assert fuel - (route - at) >= -1e-9

from routing.optimizer.types import Candidate, Plan, Purchase
from routing.services.planner import MATRIX_STATIONS, _to_measure


def plan_of(*stops):
    return Plan(
        purchases=[Purchase(candidate=s, miles=10.0) for s in stops],
        route_mi=1000.0,
        start_fuel_mi=500.0,
    )


def test_nothing_to_do_once_every_chosen_stop_is_measured():
    a = Candidate(1, 100.0, 3.0)
    assert _to_measure([a], plan_of(a), {1: 0.4}) == []


def test_unmeasured_stops_first_then_cheapest_rivals_round_robin():
    s1, s2 = Candidate(1, 100.0, 3.00), Candidate(2, 600.0, 3.00)
    near1 = [Candidate(10 + i, 100.0 + i, 3.001 + i / 1000) for i in range(40)]
    near2 = [Candidate(60 + i, 600.0 + i, 3.001 + i / 1000) for i in range(40)]
    far = Candidate(99, 350.0, 1.00)  # cheap, but 250 mi from either stop
    pricey = Candidate(98, 101.0, 3.50)  # beside a stop, but far pricier
    ask = _to_measure([s1, s2, *near1, *near2, far, pricey], plan_of(s1, s2), {})
    assert ask[:2] == [1, 2]
    assert len(ask) == MATRIX_STATIONS
    assert 99 not in ask and 98 not in ask
    # Alternates between the two stops' rival lists, cheapest first.
    assert ask[2:6] == [10, 60, 11, 61]


def test_already_measured_rivals_are_not_asked_again():
    s = Candidate(1, 100.0, 3.0)
    r = Candidate(2, 110.0, 3.0)
    assert _to_measure([s, r], plan_of(s), {2: 0.5}) == [1]


def test_rivals_more_than_the_price_slack_pricier_are_skipped():
    s = Candidate(1, 100.0, 3.00)
    ok, too_pricey = Candidate(2, 105.0, 3.10), Candidate(3, 105.0, 3.11)
    assert _to_measure([s, ok, too_pricey], plan_of(s), {}) == [1, 2]

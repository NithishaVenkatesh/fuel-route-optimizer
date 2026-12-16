from routing.optimizer.types import Candidate, Plan, Purchase
from routing.services.planner import MATRIX_STATIONS, _estimated_stops_note, _to_measure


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


def test_no_note_when_every_chosen_stop_was_measured():
    a, b = Candidate(1, 100.0, 3.0), Candidate(2, 500.0, 3.0)
    assert _estimated_stops_note(plan_of(a, b), {1: 0.4, 2: 1.0}, out_of_calls=False) is None


def test_note_counts_chosen_stops_not_rivals():
    a, b, c = Candidate(1, 100.0, 3.0), Candidate(2, 500.0, 3.0), Candidate(3, 900.0, 3.0)
    # Two of three stops unmeasured; the rivals that were never asked don't count.
    note = _estimated_stops_note(plan_of(a, b, c), {1: 0.4}, out_of_calls=True)
    assert note == (
        "2 of 3 stop detours estimated, not measured: the request had used its 3 provider calls"
    )


def test_note_names_an_unreachable_station():
    a, b = Candidate(1, 100.0, 3.0), Candidate(2, 500.0, 3.0)
    note = _estimated_stops_note(plan_of(a, b), {1: 0.4, 2: None}, out_of_calls=False)
    assert note is not None and note.startswith("1 of 2") and "could not reach" in note


def test_note_names_a_replan_after_the_last_round():
    a, b = Candidate(1, 100.0, 3.0), Candidate(2, 500.0, 3.0)
    note = _estimated_stops_note(plan_of(a, b), {1: 0.4}, out_of_calls=False)
    assert note is not None and note.startswith("1 of 2") and "measuring rounds" in note


def test_border_notes_name_each_country_and_the_stops_abroad():
    from types import SimpleNamespace

    import numpy as np

    from routing.services.planner import _border_notes
    from routing.upstream.ors import Route

    # 11 vertices, 100 mi: vertices 2-8 in Canada (mile 20-80).
    route = Route(
        lat=np.linspace(42.0, 43.0, 11), lon=np.full(11, -80.0), distance_mi=100.0,
        duration_s=1.0, abroad=((2, 8, "Canada"),),
    )  # fmt: skip
    stations = SimpleNamespace(
        country=["US", "CA"], name=["SPEEDWAY", "PETRO-CANADA"], city=["Taylor", "London"],
        state=["MI", "ON"],
    )  # fmt: skip
    trip = SimpleNamespace(stops=[SimpleNamespace(index=0), SimpleNamespace(index=1)])
    assert _border_notes(route, trip, stations) == [
        "the route passes through Canada for 60 mi (mile 20-80); "
        "add stay_in_us=true for a route that does not",
        "stop 2 (PETRO-CANADA, London, ON) is in Canada",
    ]
    home = Route(route.lat, route.lon, 100.0, 1.0)
    us_only = SimpleNamespace(stops=[SimpleNamespace(index=0)])
    assert _border_notes(home, us_only, stations) == []

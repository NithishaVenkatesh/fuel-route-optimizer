import numpy as np
import pytest

from routing.geo.detour import KNOTS_MI, TOTAL_DETOUR_MI, estimate_detour_mi


def test_passes_through_the_calibrated_knots():
    assert estimate_detour_mi(KNOTS_MI) == pytest.approx(TOTAL_DETOUR_MI)


def test_monotone_and_continuous_including_the_tail():
    d = np.linspace(0, 40, 4001)
    est = estimate_detour_mi(d)
    assert np.all(np.diff(est) >= 0)
    assert np.max(np.abs(np.diff(est))) < 0.1  # no jumps at knots or at 15 mi


def test_station_beside_the_road_still_costs_the_ramps():
    # Median measured detour for stations within 0.1 mi of the route was 0.26 mi.
    assert 0.2 < float(estimate_detour_mi(0.05)) < 0.45


def test_short_detours_are_more_circuitous_than_long_ones():
    ratio = estimate_detour_mi([0.1, 0.5, 2.0, 10.0]) / (2 * np.array([0.1, 0.5, 2.0, 10.0]))
    assert list(ratio) == sorted(ratio, reverse=True)


def test_negative_input_is_treated_as_on_route():
    assert float(estimate_detour_mi(-1.0)) == float(estimate_detour_mi(0.0))

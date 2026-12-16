import numpy as np
import pytest

from routing.services.odometer import Odometer
from routing.services.routes import _stitch
from routing.upstream.ors import Route

CAPE_MAY = Odometer(((2.1, 18.3),))  # 24.3 mi route, 16.2 mi of it on the ferry


def test_driven_miles_skip_the_crossing():
    assert CAPE_MAY.driven([1.0, 2.1, 10.0, 18.3, 24.3]) == pytest.approx([1.0, 2.1, 2.1, 2.1, 8.1])


def test_real_is_the_inverse_and_a_terminal_maps_to_the_boarding_side():
    assert CAPE_MAY.real(1.0) == 1.0
    assert CAPE_MAY.real(2.1) == pytest.approx(2.1)
    assert CAPE_MAY.real(5.0) == pytest.approx(21.2)
    for p in (0.0, 1.0, 20.0, 24.3):
        assert CAPE_MAY.real(float(CAPE_MAY.driven(p))) == pytest.approx(p)


def test_on_ferry_is_strictly_inside():
    assert list(CAPE_MAY.on_ferry([2.1, 2.2, 18.2, 18.3])) == [False, True, True, False]


def test_two_crossings_and_none():
    od = Odometer(((10.0, 20.0), (50.0, 55.0)))
    assert od.driven(60.0) == pytest.approx(45.0)
    assert od.real(45.0) == pytest.approx(60.0)
    assert Odometer().driven(7.0) == 7.0 and Odometer().real(7.0) == 7.0


def test_built_from_a_route_in_route_miles():
    r = Route(np.linspace(40, 41, 11), np.full(11, -75.0), distance_mi=100.0, duration_s=1.0,
              ferries=((2, 5),), ferry_mi=30.0)  # fmt: skip
    od = Odometer.of(r)
    assert od.ferries == (pytest.approx((20.0, 50.0)),)
    assert r.driving_mi == 70.0


def test_stitching_shifts_the_second_halfs_spans():
    a = Route(np.zeros(5), np.zeros(5), 10.0, 1.0, ferries=((1, 2),), ferry_mi=1.0)
    b = Route(np.zeros(4), np.zeros(4), 10.0, 1.0, ferries=((0, 1),), abroad=((2, 3, "Canada"),),
              ferry_mi=2.0)  # fmt: skip
    s = _stitch(a, b)
    assert s.ferries == ((1, 2), (4, 5)) and s.abroad == ((6, 7, "Canada"),)
    assert s.ferry_mi == 3.0 and len(s.lat) == 8

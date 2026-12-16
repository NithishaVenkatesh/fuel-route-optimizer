import numpy as np
import pytest

from routing.geo.corridor import StationPoints, haversine_mi, match_stations

MI_PER_DEG_LAT = 69.09


def stations(*pts, unc=0.0):
    lat = np.array([p[0] for p in pts], dtype=float)
    lon = np.array([p[1] for p in pts], dtype=float)
    return StationPoints(lat, lon, np.full(len(pts), unc))


def line(lat0, lon0, lat1, lon1, n=2):
    return np.linspace(lat0, lat1, n), np.linspace(lon0, lon1, n)


def test_haversine_one_degree_of_latitude():
    d = haversine_mi(np.array([40.0]), np.array([-90.0]), np.array([41.0]), np.array([-90.0]))
    assert d[0] == pytest.approx(MI_PER_DEG_LAT, rel=0.002)


def test_station_midway_along_a_long_segment_is_found():
    # Two vertices 100+ miles apart; the station is in the middle, a mile off.
    lat, lon = line(39.0, -90.0, 40.5, -90.0)
    m = match_stations(lat, lon, stations((39.75, -89.981)), corridor_mi=2)
    assert list(m.station) == [0]
    assert m.position_mi[0] == pytest.approx(0.75 * MI_PER_DEG_LAT, rel=0.01)
    assert m.offroute_mi[0] == pytest.approx(1.0, abs=0.05)


def test_offroute_is_isotropic():
    # One mile north of an east-west road and one mile east of a north-south road.
    ew = match_stations(
        *line(40.0, -91.0, 40.0, -89.0, 50), stations((40.0 + 1 / MI_PER_DEG_LAT, -90.0)), 3
    )
    one_mi_lon = 1 / (MI_PER_DEG_LAT * np.cos(np.radians(40.0)))
    ns = match_stations(
        *line(39.0, -90.0, 41.0, -90.0, 50), stations((40.0, -90.0 + one_mi_lon)), 3
    )
    assert ew.offroute_mi[0] == pytest.approx(1.0, abs=0.02)
    assert ns.offroute_mi[0] == pytest.approx(1.0, abs=0.02)


def test_outside_corridor_excluded_unless_location_is_uncertain():
    lat, lon = line(39.0, -90.0, 41.0, -90.0, 30)
    far = (40.0, -90.0 + 6 / (MI_PER_DEG_LAT * np.cos(np.radians(40))))  # ~6 mi east
    assert len(match_stations(lat, lon, stations(far), corridor_mi=3).station) == 0
    assert len(match_stations(lat, lon, stations(far, unc=5.0), corridor_mi=3).station) == 1


def test_out_and_back_route_yields_one_candidate_per_pass():
    lat = np.concatenate([np.linspace(39.0, 40.0, 40), np.linspace(40.0, 39.0, 40)[1:]])
    lon = np.concatenate([np.full(40, -90.0), np.full(39, -90.01)])
    m = match_stations(lat, lon, stations((39.5, -90.005)), corridor_mi=2)
    assert len(m.station) == 2
    first, second = sorted(m.position_mi)
    assert first == pytest.approx(0.5 * MI_PER_DEG_LAT, rel=0.02)
    assert second == pytest.approx(1.5 * MI_PER_DEG_LAT, rel=0.02)


def test_positions_scale_to_router_distance():
    lat, lon = line(39.0, -90.0, 40.0, -90.0, 20)
    m = match_stations(lat, lon, stations((40.0, -90.0)), corridor_mi=1, route_mi=80.0)
    assert m.position_mi[0] == pytest.approx(80.0, rel=1e-6)


def test_alaska_distances_are_true_miles():
    # Glenn Highway-ish north-south stretch near Anchorage; Albers is badly scaled here.
    lat, lon = line(61.2, -149.9, 61.6, -149.9, 30)
    one_mi_lon = 1 / (MI_PER_DEG_LAT * np.cos(np.radians(61.4)))
    m = match_stations(lat, lon, stations((61.4, -149.9 + 2 * one_mi_lon)), corridor_mi=3)
    assert m.offroute_mi[0] == pytest.approx(2.0, abs=0.05)


def test_station_near_the_far_end_projects_to_the_end():
    lat, lon = line(39.0, -90.0, 40.0, -90.0, 10)
    m = match_stations(lat, lon, stations((40.01, -90.0)), corridor_mi=2, route_mi=69.0)
    assert m.position_mi[0] == pytest.approx(69.0, rel=1e-6)
    assert m.offroute_mi[0] == pytest.approx(0.69, abs=0.05)


def test_degenerate_inputs():
    assert (
        len(match_stations(np.array([40.0]), np.array([-90.0]), stations((40, -90)), 3).station)
        == 0
    )
    lat, lon = line(39.0, -90.0, 40.0, -90.0)
    empty = StationPoints(np.empty(0), np.empty(0), np.empty(0))
    assert len(match_stations(lat, lon, empty, 3).station) == 0


def test_many_stations_vectorised():
    rng = np.random.default_rng(0)
    lat, lon = line(35.0, -100.0, 40.0, -90.0, 500)
    pts = StationPoints(rng.uniform(34, 41, 5000), rng.uniform(-101, -89, 5000), np.zeros(5000))
    m = match_stations(lat, lon, pts, corridor_mi=3)
    assert (m.offroute_mi <= 3 + 1e-9).all()
    assert len(set(m.station.tolist())) == len(m.station)  # straight route: one pass each


def test_positions_are_miles_along_the_full_line_not_the_simplified_one():
    # A road that weaves 40 m either side of a straight line every 600 m:
    # simplification (50 m) straightens it, but the miles driven, which ferry spans
    # and detour gates use, are those of the weaving line. A station at its far end
    # sits at that full length, not the straightened one.
    n = 20_001
    lat = np.linspace(40.0, 41.0, n)
    north_m = (lat - 40.0) * 111_000
    lon = -90.0 + 40 * np.sin(2 * np.pi * north_m / 600) / (111_320 * np.cos(np.radians(40.5)))
    full = float(haversine_mi(lat[:-1], lon[:-1], lat[1:], lon[1:]).sum())
    assert full > MI_PER_DEG_LAT + 2  # the weave really lengthens it
    m = match_stations(lat, lon, stations((41.0, -90.0)), corridor_mi=1)
    assert m.position_mi[0] == pytest.approx(full, abs=0.1)

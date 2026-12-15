"""Guards against accidental slowdowns. Bounds are generous for slow CI runners;
locally a 300-station coast-to-coast corridor takes ~12 ms (DP) and ~19 ms (matching)."""

import random
import time

import numpy as np

from routing.geo.corridor import StationPoints, match_stations
from routing.optimizer.dp import plan_with_detours
from routing.optimizer.types import Candidate


def _best_of(fn, n=3):
    times = []
    for _ in range(n):
        t = time.perf_counter()
        fn()
        times.append(time.perf_counter() - t)
    return min(times)


def test_dp_on_a_dense_coast_to_coast_corridor():
    rng = random.Random(0)
    cands = [
        Candidate(i, rng.uniform(0, 2800), rng.uniform(2.9, 4.5), rng.uniform(0, 4))
        for i in range(300)
    ]
    assert _best_of(lambda: plan_with_detours(cands, 2800, 500, 500)) < 0.25
    assert _best_of(lambda: plan_with_detours(cands, 2800, 500, 500, max_stops=8), n=1) < 1.0


def test_matching_a_long_route_against_every_station():
    rng = np.random.default_rng(1)
    t = np.linspace(0, 1, 30000)
    lat, lon = 34 + 6 * t + 0.3 * np.sin(t * 60), -118 + 44 * t + 0.2 * np.cos(t * 40)
    pts = StationPoints(
        rng.uniform(25, 49, 6738), rng.uniform(-124, -67, 6738), rng.choice([0.1, 0.5, 10.0], 6738)
    )
    assert _best_of(lambda: match_stations(lat, lon, pts, 3.0, 2800.0)) < 0.25

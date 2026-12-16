"""The map page decodes the route polyline in the browser; check that decoder."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from routing.upstream import polyline_encode

TEMPLATE = Path(__file__).resolve().parent.parent / "routing/templates/routing/map.html"


def _decoder_js() -> str:
    html = TEMPLATE.read_text()
    m = re.search(r"function decodePolyline\(s\) \{.*?\n  \}\n", html, re.S)
    assert m, "decodePolyline not found in map.html"
    return m.group(0)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_browser_decoder_matches_the_python_encoder():
    rng = np.random.default_rng(7)
    lat = np.round(np.cumsum(rng.normal(0, 0.05, 500)) + 38.5, 5)
    lon = np.round(np.cumsum(rng.normal(0, 0.05, 500)) - 120.2, 5)
    encoded = polyline_encode.encode(lat, lon)
    script = _decoder_js() + f"console.log(JSON.stringify(decodePolyline({encoded!r})));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    got = np.array(json.loads(out.stdout))
    assert got.shape == (500, 2)
    assert np.allclose(got[:, 0], lat, atol=1e-9) and np.allclose(got[:, 1], lon, atol=1e-9)

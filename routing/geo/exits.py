"""Locate 'I-44, EXIT 283' style addresses at the actual OSM motorway exit.

Built offline from per-state extracts (Overpass or Geofabrik, same JSON shape):
motorway_junction nodes plus the motorway/trunk ways they sit on. A junction's
road comes from its parent way's `ref` ("I 44", "I 44;US 69", "US 131").
Index key: (state, road number, exit number).
"""

from __future__ import annotations

import json
import re
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from routing.geo.roads import clean_address

from .corridor import haversine_mi

_ROAD = re.compile(r"\s*(I|US|SR|HWY|CR|[A-Z]{2})\s*(\d+)")
_EXIT = re.compile(r"\bEXIT\s*(\d+)")
_MILE = re.compile(r"\b(?:MM|MILE\s*MARKER)\s*(\d+)")
_STRIP = re.compile(r"\b(?:EXIT|MM|MILE\s*MARKER)\s*[\w.]*")
MILE_MARKER_TOLERANCE = 5
CARRIAGEWAY_SPREAD_MI = 3.0  # both sides of one exit are well within this


def road_number(text: str) -> str | None:
    """'I-44' / 'I 44' / 'Interstate 44' / 'US-69' -> '44' / '69'; None if no number."""
    s = text.upper().replace("INTERSTATE", "I").replace("-", " ")
    m = _ROAD.match(s)
    return m.group(2) if m else None


def address_roads(address: str) -> list[str]:
    """Road numbers named in an address, in order: 'I-81, EXIT 273 & SR-703/SR-292'."""
    out: list[str] = []
    for part in re.split(r"[&,/]", clean_address(address)):
        # "I-94 EXIT 16" names the road and the exit in one part: drop the exit or
        # mile-marker token, keep the road.
        part = _STRIP.sub(" ", part).replace("=", "-")
        n = road_number(part)
        if n and n not in out:
            out.append(n)
    return out


@dataclass(frozen=True, slots=True)
class ExitHit:
    lat: float
    lon: float
    method: str  # "exit" | "mile_marker"


class ExitIndex:
    def __init__(self) -> None:
        self._exact: dict[tuple[str, str, str], list[tuple[float, float]]] = defaultdict(list)
        self._by_road: dict[tuple[str, str], list[tuple[int, float, float]]] = defaultdict(list)

    @classmethod
    def from_dir(cls, directory: Path) -> ExitIndex:
        idx = cls()
        for f in sorted(directory.glob("??.json")):
            idx.add_state(f.stem.upper(), json.loads(f.read_text())["elements"])
        return idx

    def add_state(self, state: str, elements: Iterable[dict[str, Any]]) -> None:
        elements = list(elements)
        way_ref = {
            e["id"]: e["tags"]["ref"] for e in elements if e["type"] == "way" and "tags" in e
        }
        node_roads: dict[int, set[str]] = defaultdict(set)
        for e in elements:
            if e["type"] == "way" and "nodes" in e and e["id"] in way_ref:
                roads = {r for r in (road_number(p) for p in way_ref[e["id"]].split(";")) if r}
                for n in e["nodes"]:
                    node_roads[n] |= roads
        for e in elements:
            if e["type"] != "node" or "ref" not in e.get("tags", {}):
                continue
            for token in re.split(r"[;/ ]", e["tags"]["ref"]):
                m = re.match(r"(\d+)", token)
                if not m:
                    continue
                for road in node_roads.get(e["id"], ()):
                    self._exact[(state, road, m.group(1))].append((e["lat"], e["lon"]))
                    self._by_road[(state, road)].append((int(m.group(1)), e["lat"], e["lon"]))

    def locate(
        self, state: str, address: str, hint: tuple[float, float] | None = None
    ) -> ExitHit | None:
        """hint: the station's city point, used to pick among far-apart candidates."""
        a = clean_address(address)
        roads = address_roads(a)
        if m := _EXIT.search(a):
            for road in roads:
                pts = self._exact.get((state, road, m.group(1)))
                if pts:
                    picked = _pick(pts, hint)
                    if picked:
                        return ExitHit(*picked, "exit")
            return None
        if m := _MILE.search(a):
            # Most states number exits by milepost, so the nearest exit on that road
            # is within a few miles of the marker.
            mile = int(m.group(1))
            for road in roads:
                exits = self._by_road.get((state, road))
                if not exits:
                    continue
                num, lat, lon = min(exits, key=lambda x: abs(x[0] - mile))
                if abs(num - mile) <= MILE_MARKER_TOLERANCE:
                    return ExitHit(lat, lon, "mile_marker")
        return None


def _pick(
    pts: list[tuple[float, float]], hint: tuple[float, float] | None
) -> tuple[float, float] | None:
    """One location from the junction nodes sharing a key.

    Both carriageways of an exit carry the same number a few hundred metres apart:
    average those. Points far apart are different exits (a reused number); choose
    the one nearest the hint, or give up rather than average across the state.
    """
    lat = [p[0] for p in pts]
    lon = [p[1] for p in pts]
    la, lo = np.array(lat), np.array(lon)
    spread = haversine_mi(la, lo, np.full(len(la), la.mean()), np.full(len(lo), lo.mean())).max()
    if spread <= CARRIAGEWAY_SPREAD_MI:
        return float(la.mean()), float(lo.mean())
    if hint is None:
        return None
    d = haversine_mi(la, lo, np.full(len(la), hint[0]), np.full(len(lo), hint[1]))
    i = int(d.argmin())
    near = d <= d[i] + 2 * CARRIAGEWAY_SPREAD_MI
    return float(la[near].mean()), float(lo[near].mean())

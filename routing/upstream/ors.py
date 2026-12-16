"""Client for the HeiGIT openrouteservice directions and Pelias geocoding APIs.

One persistent httpx.Client per process (connection reuse avoids a TLS handshake
per request). Every call has a timeout. 429 and 5xx are retried once with jitter;
everything else maps to a typed error the API layer turns into a status code.
The API key travels in the Authorization header and is never logged.
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx
import numpy as np
import numpy.typing as npt

from . import polyline

log = logging.getLogger(__name__)
METERS_PER_MILE = 1609.344


class UpstreamError(Exception):
    """Base class for routing-provider failures."""


class Unavailable(UpstreamError):
    """Provider down, timing out, rate limiting us, or misconfigured (HTTP 503)."""


class PointNotRoutable(UpstreamError):
    """No road within the snapping radius of an input point (ORS 2010)."""

    def __init__(self, index: int, message: str) -> None:
        super().__init__(message)
        self.index = index


class NoRoute(UpstreamError):
    """Points are routable but not connected by road, e.g. Hawaii (ORS 2009)."""


class RouteTooLong(UpstreamError):
    """Route exceeds the provider's distance limit (ORS 2004)."""


# ORS extra_info codes. waytype 9 is a ferry; countryinfo ids come from the borders
# data ORS is built with (214 is the US).
FERRY_WAYTYPE = 9
US_COUNTRY_ID = 214
COUNTRY_NAMES = {35: "Canada", 128: "Mexico"}

# Routing profile per vehicle. A truck routes as a US tractor-trailer at the federal
# limits (13.5 ft tall, 8.5 ft wide, 72 ft long, 80,000 lb, 20,000 lb a single axle),
# so it keeps off truck-banned parkways, low bridges and weight-limited roads.
Vehicle = Literal["truck", "car"]
PROFILES: dict[str, str] = {"truck": "driving-hgv", "car": "driving-car"}
TRUCK_RESTRICTIONS = {
    "height": 4.11,
    "width": 2.59,
    "length": 21.95,
    "weight": 36.29,
    "axleload": 9.07,
}
_PROFILE_IN_URL = re.compile(r"/driving-[a-z]+(?=/|$)")


def for_vehicle(url: str, vehicle: Vehicle) -> str:
    """The provider URL with its profile segment set for the vehicle."""
    if not _PROFILE_IN_URL.search(url):
        raise ValueError(f"no /driving-<profile> segment in {url!r}")
    return _PROFILE_IN_URL.sub("/" + PROFILES[vehicle], url, count=1)


Span = tuple[int, int]  # [from, to] vertex indices into the geometry


@dataclass(frozen=True)
class Route:
    lat: npt.NDArray[np.float64]
    lon: npt.NDArray[np.float64]
    distance_mi: float
    duration_s: float
    warnings: list[str] = field(default_factory=list)
    ferries: tuple[Span, ...] = ()  # stretches crossed by ferry
    abroad: tuple[tuple[int, int, str], ...] = ()  # (from, to, country) outside the US
    ferry_mi: float = 0.0

    @property
    def driving_mi(self) -> float:
        """Miles driven, i.e. that burn fuel: the route less its ferry crossings."""
        return self.distance_mi - self.ferry_mi


@dataclass(frozen=True, slots=True)
class GeocodeHit:
    lat: float
    lon: float
    label: str
    country: str


@dataclass
class OrsClient:
    api_key: str
    directions_url: str
    geocode_url: str
    timeout_s: float = 10.0
    matrix_url: str = ""
    transport: httpx.BaseTransport | None = None
    retry_base_s: float = 0.4
    rate_remaining: dict[str, int] = field(default_factory=dict)
    # Called with the kind ("directions", "matrix", "geocode") before a retry, so the
    # caller's daily budget counts every request the provider sees, not just the first.
    on_retry: Callable[[str], None] | None = None

    def __post_init__(self) -> None:
        self._http = httpx.Client(
            timeout=httpx.Timeout(self.timeout_s, connect=3.0),
            headers={"Authorization": self.api_key, "Accept-Encoding": "gzip"},
            transport=self.transport,
        )

    def close(self) -> None:
        self._http.close()

    # -- directions -------------------------------------------------------
    def route(
        self,
        points: list[tuple[float, float]],
        avoid_borders: bool = False,
        avoid_ferries: bool = False,
        vehicle: Vehicle = "truck",
    ) -> Route:
        """points: [(lat, lon), ...] start, optional vias, finish.

        avoid_borders: never cross a national border. Detroit to Buffalo is then 359 mi
        through Ohio and Pennsylvania instead of 255 mi through Ontario.
        avoid_ferries: never board a ferry. Cape May to Lewes is then 170 mi by road
        instead of 24 mi with 16 of them on the ferry.

        The same call returns which stretches are ferries and which are outside the US
        (extra_info waytype and countryinfo), so neither costs an extra call.
        """
        body: dict[str, Any] = {
            "coordinates": [[lon, lat] for lat, lon in points],
            "instructions": False,
            "elevation": False,
            "geometry_simplify": False,
            "extra_info": ["waytype", "countryinfo"],
        }
        options: dict[str, Any] = {}
        if vehicle == "truck":
            options["vehicle_type"] = "hgv"
            options["profile_params"] = {"restrictions": dict(TRUCK_RESTRICTIONS)}
        if avoid_borders:
            options["avoid_borders"] = "all"
        if avoid_ferries:
            options["avoid_features"] = ["ferries"]
        if options:
            body["options"] = options
        url = for_vehicle(self.directions_url, vehicle)
        data = self._send("POST", url, json=body, kind="directions")
        routes = data.get("routes") or []
        if not routes:
            raise Unavailable("router returned no routes")
        r = routes[0]
        lat, lon = polyline.decode(r["geometry"])
        summary = r.get("summary", {})
        warnings = [w.get("message", "") for w in r.get("warnings", [])]
        extras = r.get("extras") or {}
        waytype = extras.get("waytype") or {}
        ferries = tuple(
            (int(a), int(b)) for a, b, v in waytype.get("values", []) if int(v) == FERRY_WAYTYPE
        )
        ferry_m = sum(
            float(s.get("distance", 0.0))
            for s in waytype.get("summary", [])
            if int(s.get("value", -1)) == FERRY_WAYTYPE
        )
        abroad = tuple(
            (int(a), int(b), COUNTRY_NAMES.get(int(v), "another country"))
            for a, b, v in (extras.get("countryinfo") or {}).get("values", [])
            if int(v) != US_COUNTRY_ID
        )
        return Route(
            lat=lat,
            lon=lon,
            distance_mi=float(summary.get("distance", 0.0)) / METERS_PER_MILE,
            duration_s=float(summary.get("duration", 0.0)),
            warnings=warnings,
            ferries=ferries,
            abroad=abroad,
            ferry_mi=ferry_m / METERS_PER_MILE,
        )

    # -- matrix -----------------------------------------------------------
    def matrix(
        self,
        points: list[tuple[float, float]],
        sources: list[int],
        destinations: list[int],
        vehicle: Vehicle = "truck",
    ) -> list[list[float | None]]:
        """Road miles from each source to each destination; None where unroutable.

        points: [(lat, lon), ...]. One call; the free tier allows
        len(sources) * len(destinations) <= 3,500.
        """
        if not self.matrix_url:
            raise Unavailable("matrix service is not configured")
        body = {
            "locations": [[lon, lat] for lat, lon in points],
            "sources": sources,
            "destinations": destinations,
            "metrics": ["distance"],
            "units": "mi",
        }
        # The matrix takes the profile but not the dimensions: a station's access road
        # is measured as a truck road, without the height and weight limits.
        data = self._send("POST", for_vehicle(self.matrix_url, vehicle), json=body, kind="matrix")
        rows = data.get("distances")
        if not isinstance(rows, list) or len(rows) != len(sources):
            raise Unavailable("matrix returned no distances")
        out: list[list[float | None]] = []
        for row in rows:
            if not isinstance(row, list) or len(row) != len(destinations):
                raise Unavailable("matrix returned a malformed row")
            out.append([None if v is None else float(v) for v in row])
        return out

    # -- geocoding --------------------------------------------------------
    def geocode(self, text: str) -> GeocodeHit | None:
        # No country filter: forcing US results turns "Toronto" into Toronto, Ohio.
        # The caller checks the hit is actually in the US instead.
        params = {"text": text, "size": 1}
        data = self._send("GET", self.geocode_url, params=params, kind="geocode")
        feats = data.get("features") or []
        if not feats:
            return None
        f = feats[0]
        lon, lat = f["geometry"]["coordinates"]
        props = f.get("properties", {})
        return GeocodeHit(
            lat=float(lat),
            lon=float(lon),
            label=str(props.get("label", text)),
            country=str(props.get("country_a", "")),
        )

    # -- transport --------------------------------------------------------
    def _send(self, method: str, url: str, *, kind: str, **kw: Any) -> dict[str, Any]:
        for attempt in (1, 2):
            try:
                resp = self._http.request(method, url, **kw)
            except httpx.TimeoutException as exc:
                if attempt == 1:
                    self._before_retry(kind)
                    self._sleep(attempt)
                    continue
                raise Unavailable(f"{kind} timed out") from exc
            except httpx.HTTPError as exc:
                raise Unavailable(f"{kind} request failed: {type(exc).__name__}") from exc

            remaining = resp.headers.get("x-ratelimit-remaining")
            if remaining is not None and remaining.isdigit():
                self.rate_remaining[kind] = int(remaining)

            if resp.status_code == 200:
                try:
                    payload: dict[str, Any] = resp.json()
                except ValueError as exc:
                    raise Unavailable(f"{kind} returned invalid JSON") from exc
                return payload
            if resp.status_code in (429, 500, 502, 503, 504) and attempt == 1:
                self._before_retry(kind)
                self._sleep(attempt, resp.headers.get("retry-after"))
                continue
            self._raise_for(resp, kind)
        raise Unavailable(f"{kind} failed")  # pragma: no cover - loop always returns/raises

    def _before_retry(self, kind: str) -> None:
        if self.on_retry is not None:
            self.on_retry(kind)

    def _sleep(self, attempt: int, retry_after: str | None = None) -> None:
        delay = self.retry_base_s * attempt * (1 + random.random())
        if retry_after and retry_after.isdigit():
            delay = min(float(retry_after), 2.0)
        time.sleep(delay)

    @staticmethod
    def _raise_for(resp: httpx.Response, kind: str) -> None:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        code = err.get("code") if isinstance(err, dict) else None
        message = err.get("message", "") if isinstance(err, dict) else str(err)
        log.warning("%s upstream error status=%s code=%s", kind, resp.status_code, code)
        if code == 2010:
            idx = 0
            if "coordinate " in message:
                tail = message.split("coordinate ", 1)[1].split(":", 1)[0]
                idx = int(tail) if tail.isdigit() else 0
            raise PointNotRoutable(idx, message)
        if code == 2009:
            raise NoRoute(message)
        if code == 2004:
            raise RouteTooLong(message)
        if resp.status_code in (401, 403):
            raise Unavailable(f"{kind} rejected our credentials")
        raise Unavailable(f"{kind} failed with HTTP {resp.status_code}")
